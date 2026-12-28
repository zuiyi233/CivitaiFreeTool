# -*- coding: utf-8 -*-
"""批量试跑：任务存储（SQLite）、公共工具与画廊导出。

任务模型：run → 每个 LoRA × 2 prompt（real / cartoon）= 2 个 job；
pending → leased → running → done / failed / skipped；租约 TTL + 心跳续租 + 失败重试上限。
单机模式用 LocalStore（状态落插件状态目录，结果图落 ComfyUI output/cft_test/）；
中转模式由 RelayServer 暴露同一份 Store。本模块不依赖 ComfyUI 运行时。
"""

import hashlib
import html
import json
import os
import re
import socket
import sqlite3
import threading
import time
import uuid

try:
    from . import state, testrun_templates
except ImportError:  # relay.py 独立运行时按顶层模块导入
    import state
    import testrun_templates

PROTOCOL = 1
LEASE_TTL = 120.0
MAX_ATTEMPTS = 2
POLL_INTERVAL = 1.0
HEARTBEAT_EVERY = 10.0
JOB_TIMEOUT = 900.0
MAX_LORAS = 500
PROMPT_KEYS = testrun_templates.PROMPT_KEYS
MARK_VALUES = ("", "keep", "drop", "maybe")
RUN_STATUSES = ("running", "paused", "cancelled", "done")
JOB_TERMINAL = ("done", "failed", "skipped")
AUTOSTART = True  # 测试/离线巡检可关掉后台线程

_PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
_SAFE_RE = re.compile(r"[^0-9A-Za-z\u3400-\u9fff._-]+")


# ---------------------------------------------------------------- 基础工具

def _now():
    return time.time()


def _safe_stem(name):
    """文件名安全化：保留字母数字/CJK/._-，其余压成下划线，截 60 字。"""
    text = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    text = os.path.splitext(text)[0]
    text = _SAFE_RE.sub("_", text).strip("._-") or "lora"
    return text[:60]


def lora_key(name):
    """LoRA 身份键：相对路径归一化后的 sha256 前 16 位（跨节点一致）。"""
    norm = str(name or "").replace("\\", "/").strip().casefold()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def job_filename(lora_name, prompt_key, seed):
    if not lora_name:
        return "_baseline__%s__s%d.png" % (prompt_key, int(seed))
    return "%s__%s__s%d.png" % (_safe_stem(lora_name), prompt_key, int(seed))


def _safe_name(name):
    """中转文件路径里的单段文件名：禁止路径分隔符与 ..。"""
    text = str(name or "")
    if not text or text in (".", "..") or "/" in text or "\\" in text or "\x00" in text:
        raise ValueError("非法文件名")
    return text


def _json_bytes(obj):
    return json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")


_VIRTUAL_IFACE_HINTS = ("vethernet", "hyper-v", "wsl", "docker", "vmware", "virtualbox",
                        "tailscale", "zerotier", "mihomo", "clash", "tun", "loopback",
                        "bluetooth", "npcap", "vpn", "wireguard", "openvpn")


def _ip_kind(ip):
    """候选 IP 的优先级：局域网私网 > Tailscale/CGNAT > 其他；回环/链路本地/代理 TUN 段返回 None。"""
    try:
        parts = [int(x) for x in str(ip).split(".")]
    except (TypeError, ValueError):
        return None
    if len(parts) != 4 or any(p < 0 or p > 255 for p in parts):
        return None
    a, b = parts[0], parts[1]
    if a == 127 or (a == 169 and b == 254):
        return None
    if a == 198 and b in (18, 19):  # Clash/Mihomo TUN 等代理虚拟网卡常用基准段
        return None
    if a == 192 and b == 168:
        return 0
    if a == 172 and 16 <= b <= 31:
        return 1
    if a == 10:
        return 2
    if a == 100 and 64 <= b <= 127:  # Tailscale / CGNAT
        return 3
    return 4


def _lan_ip():
    """挑本机局域网地址：优先真实私网网卡，跳过代理 TUN / Hyper-V / Tailscale 等虚拟网卡。"""
    candidates = []
    try:
        import psutil
        for name, addrs in psutil.net_if_addrs().items():
            low = str(name or "").lower()
            if any(hint in low for hint in _VIRTUAL_IFACE_HINTS):
                continue
            for addr in addrs:
                if getattr(addr, "family", None) == socket.AF_INET:
                    candidates.append(addr.address)
    except Exception:
        pass
    if not candidates:
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                candidates.append(info[4][0])
        except Exception:
            pass
    ranked = []
    for ip in candidates:
        kind = _ip_kind(ip)
        if kind is not None:
            ranked.append((kind, ip))
    if ranked:
        ranked.sort()
        return ranked[0][1]
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
            if _ip_kind(ip) is not None:
                return ip
        finally:
            sock.close()
    except Exception:
        pass
    return "127.0.0.1"


def _comfy_port():
    try:
        from server import PromptServer
        port = getattr(PromptServer.instance, "port", None)
        if port:
            return int(port)
    except Exception:
        pass
    try:
        import comfy.cli_args
        port = getattr(comfy.cli_args.args, "port", None)
        if port:
            return int(port)
    except Exception:
        pass
    try:
        return int(os.environ.get("COMFYUI_PORT") or 8188)
    except ValueError:
        return 8188


def _default_data_dir():
    try:
        return state.data_dir()
    except Exception:
        return os.path.join(_PLUGIN_DIR, "data")


def _default_output_dir():
    try:
        import folder_paths
        return folder_paths.get_output_directory()
    except Exception:
        return os.path.join(_PLUGIN_DIR, "data", "output")


def _default_lora_cache_dir():
    try:
        import folder_paths
        models_dir = getattr(folder_paths, "models_dir", "")
        if models_dir:
            return os.path.join(models_dir, "loras", "cft_test_cache")
        paths = folder_paths.get_folder_paths("loras")
        if paths:
            return os.path.join(os.path.dirname(paths[0]), "cft_test_cache")
    except Exception:
        pass
    return os.path.join(_PLUGIN_DIR, "data", "loras_cache")


def ensure_lora_cache_registered():
    """把按需拉取的 LoRA 缓存目录注册成 ComfyUI 的 loras 文件夹（幂等）。"""
    cache = _default_lora_cache_dir()
    try:
        os.makedirs(cache, exist_ok=True)
    except OSError:
        return ""
    try:
        import folder_paths
        entry = folder_paths.folder_names_and_paths.get("loras")
        if entry and cache not in entry[0]:
            entry[0].append(cache)
    except Exception:
        pass
    return cache


# ---------------------------------------------------------------- Store（SQLite）

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL,
  status TEXT NOT NULL,
  template_id TEXT NOT NULL,
  template_version INTEGER NOT NULL DEFAULT 1,
  params_json TEXT NOT NULL,
  created_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  idx INTEGER NOT NULL,
  lora_name TEXT NOT NULL DEFAULT '',
  lora_key TEXT NOT NULL,
  prompt_key TEXT NOT NULL,
  prompt_idx INTEGER NOT NULL,
  seed INTEGER NOT NULL,
  strength REAL NOT NULL,
  strength_clip REAL,
  prompt TEXT NOT NULL DEFAULT '',
  negative TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'pending',
  node_id TEXT NOT NULL DEFAULT '',
  lease_until REAL NOT NULL DEFAULT 0,
  attempt INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL DEFAULT 2,
  prompt_id TEXT NOT NULL DEFAULT '',
  filename TEXT NOT NULL DEFAULT '',
  error TEXT NOT NULL DEFAULT '',
  duration_ms INTEGER NOT NULL DEFAULT 0,
  started_at REAL NOT NULL DEFAULT 0,
  finished_at REAL NOT NULL DEFAULT 0,
  image_sha256 TEXT NOT NULL DEFAULT '',
  width INTEGER NOT NULL DEFAULT 0,
  height INTEGER NOT NULL DEFAULT 0,
  worker_name TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_jobs_run ON jobs(run_id, idx);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status, lease_until);
CREATE TABLE IF NOT EXISTS marks (
  run_id TEXT NOT NULL,
  lora_key TEXT NOT NULL,
  mark TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  updated_at REAL NOT NULL DEFAULT 0,
  node_id TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (run_id, lora_key)
);
CREATE TABLE IF NOT EXISTS nodes (
  node_id TEXT PRIMARY KEY,
  name TEXT NOT NULL DEFAULT '',
  url TEXT NOT NULL DEFAULT '',
  version TEXT NOT NULL DEFAULT '',
  comfyui TEXT NOT NULL DEFAULT '',
  gpu TEXT NOT NULL DEFAULT '',
  vram_gb REAL NOT NULL DEFAULT 0,
  families_json TEXT NOT NULL DEFAULT '[]',
  models_json TEXT NOT NULL DEFAULT '{}',
  has_loras INTEGER NOT NULL DEFAULT 0,
  last_seen REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS profiles (
  lora_key TEXT PRIMARY KEY,
  lora_name TEXT NOT NULL DEFAULT '',
  data_json TEXT NOT NULL DEFAULT '{}',
  updated_at REAL NOT NULL DEFAULT 0,
  node_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS auto_profiles (
  lora_key TEXT PRIMARY KEY,
  lora_name TEXT NOT NULL DEFAULT '',
  data_json TEXT NOT NULL DEFAULT '{}',
  sig_key TEXT NOT NULL DEFAULT '',
  cache_v INTEGER NOT NULL DEFAULT 0,
  updated_at REAL NOT NULL DEFAULT 0,
  node_id TEXT NOT NULL DEFAULT ''
);
"""

_JOB_FIELDS = ("id", "run_id", "idx", "lora_name", "lora_key", "prompt_key", "prompt_idx",
               "seed", "strength", "strength_clip", "prompt", "negative", "status", "node_id", "lease_until",
               "attempt", "max_attempts", "prompt_id", "filename", "error", "duration_ms",
               "started_at", "finished_at", "image_sha256", "width", "height", "worker_name")


class Store:
    """SQLite 任务库。单连接 + RLock 串行化；WAL 让读写互不阻塞。"""

    def __init__(self, db_path, results_dir="", lora_cache_dir=""):
        self.db_path = db_path
        self.results_dir = results_dir or os.path.join(os.path.dirname(db_path), "results")
        self.lora_cache_dir = lora_cache_dir or os.path.join(os.path.dirname(db_path), "loras")
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False, timeout=30.0)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA busy_timeout=30000")
            try:
                self._conn.execute("PRAGMA journal_mode=WAL")
            except sqlite3.OperationalError:
                pass  # 另一个进程正在写：WAL 已由先打开者设置，继续用 busy_timeout 等锁
            self._conn.execute("PRAGMA synchronous=NORMAL")
            for attempt in range(5):
                try:
                    self._conn.executescript(_SCHEMA)
                    self._conn.commit()
                    break
                except sqlite3.OperationalError:
                    if attempt == 4:
                        raise
                    time.sleep(0.2)
            self._migrate()

    def _migrate(self):
        """老库补列：jobs 的 prompt / strength_clip（SQLite 没有 ADD COLUMN IF NOT EXISTS）。"""
        with self._lock:
            cols = {row["name"] for row in self._conn.execute("PRAGMA table_info(jobs)").fetchall()}
            with self._conn:
                if "prompt" not in cols:
                    self._conn.execute("ALTER TABLE jobs ADD COLUMN prompt TEXT NOT NULL DEFAULT ''")
                if "strength_clip" not in cols:
                    self._conn.execute("ALTER TABLE jobs ADD COLUMN strength_clip REAL")
                if "negative" not in cols:
                    self._conn.execute("ALTER TABLE jobs ADD COLUMN negative TEXT NOT NULL DEFAULT ''")

    def close(self):
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    # ---- 内部 ----

    def _row_job(self, row):
        return {k: row[k] for k in _JOB_FIELDS}

    def _row_run(self, row):
        try:
            params = json.loads(row["params_json"] or "{}")
        except ValueError:
            params = {}
        return {
            "id": row["id"], "name": row["name"], "created_at": row["created_at"],
            "updated_at": row["updated_at"], "status": row["status"],
            "template_id": row["template_id"], "template_version": row["template_version"],
            "params": params, "created_by": row["created_by"],
        }

    def _progress(self, jobs):
        counts = {"total": len(jobs), "pending": 0, "leased": 0, "running": 0,
                  "done": 0, "failed": 0, "skipped": 0}
        for j in jobs:
            key = j["status"] if j["status"] in counts else "pending"
            counts[key] += 1
        counts["active"] = counts["pending"] + counts["leased"] + counts["running"]
        return counts

    def _refresh_run_status(self, run_id):
        row = self._conn.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()
        if not row or row["status"] == "cancelled":
            return
        rows = self._conn.execute("SELECT status FROM jobs WHERE run_id=?", (run_id,)).fetchall()
        active = sum(1 for r in rows if r["status"] in ("pending", "leased", "running"))
        if active == 0 and row["status"] in ("running", "paused"):
            self._conn.execute("UPDATE runs SET status='done', updated_at=? WHERE id=?",
                               (_now(), run_id))
        elif active > 0 and row["status"] == "done":
            self._conn.execute("UPDATE runs SET status='running', updated_at=? WHERE id=?",
                               (_now(), run_id))

    # ---- run ----

    def create_run(self, run):
        run_id = str(run.get("id") or "").strip() or (
            time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6])
        now = _now()
        params = run.get("params") if isinstance(run.get("params"), dict) else {}
        jobs = run.get("jobs") if isinstance(run.get("jobs"), list) else []
        if not jobs:
            raise ValueError("run 没有任务")
        with self._lock:
            with self._conn:
                self._conn.execute(
                    "INSERT INTO runs(id,name,created_at,updated_at,status,template_id,"
                    "template_version,params_json,created_by) VALUES(?,?,?,?,?,?,?,?,?)",
                    (run_id, str(run.get("name") or "批量试跑")[:120], now, now, "running",
                     str(run.get("template_id") or ""), int(run.get("template_version") or 1),
                     json.dumps(params, ensure_ascii=False), str(run.get("created_by") or "")))
                for idx, job in enumerate(jobs):
                    strength = float(job.get("strength") if job.get("strength") is not None else 0.8)
                    clip = job.get("strength_clip")
                    self._conn.execute(
                        "INSERT INTO jobs(id,run_id,idx,lora_name,lora_key,prompt_key,prompt_idx,"
                        "seed,strength,strength_clip,prompt,negative,status,max_attempts,filename) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (uuid.uuid4().hex[:12], run_id, idx, str(job.get("lora_name") or ""),
                         str(job.get("lora_key") or ""), str(job.get("prompt_key") or ""),
                         int(job.get("prompt_idx") or 0), int(job.get("seed") or 0),
                         strength, None if clip is None else float(clip),
                         str(job.get("prompt") or ""), str(job.get("negative") or ""),
                         "pending", MAX_ATTEMPTS, str(job.get("filename") or "")))
        return self.get_run(run_id)

    def get_run(self, run_id):
        with self._lock:
            row = self._conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            if not row:
                return None
            jobs = [self._row_job(r) for r in self._conn.execute(
                "SELECT * FROM jobs WHERE run_id=? ORDER BY idx", (run_id,)).fetchall()]
            marks = [dict(r) for r in self._conn.execute(
                "SELECT * FROM marks WHERE run_id=?", (run_id,)).fetchall()]
        run = self._row_run(row)
        run["progress"] = self._progress(jobs)
        return {"run": run, "jobs": jobs, "marks": marks}

    def list_runs(self, limit=30):
        limit = max(1, min(200, int(limit or 30)))
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
            out = []
            for row in rows:
                run = self._row_run(row)
                jobs = [self._row_job(r) for r in self._conn.execute(
                    "SELECT * FROM jobs WHERE run_id=?", (row["id"],)).fetchall()]
                run["progress"] = self._progress(jobs)
                out.append(run)
        return out

    def run_action(self, run_id, action):
        action = str(action or "").strip().lower()
        now = _now()
        with self._lock:
            row = self._conn.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()
            if not row:
                return None
            with self._conn:
                if action == "pause":
                    if row["status"] == "running":
                        self._conn.execute("UPDATE runs SET status='paused', updated_at=? WHERE id=?",
                                           (now, run_id))
                elif action == "resume":
                    if row["status"] == "paused":
                        self._conn.execute("UPDATE runs SET status='running', updated_at=? WHERE id=?",
                                           (now, run_id))
                elif action == "cancel":
                    self._conn.execute("UPDATE runs SET status='cancelled', updated_at=? WHERE id=?",
                                       (now, run_id))
                    self._conn.execute(
                        "UPDATE jobs SET status='skipped', error='已取消', finished_at=? "
                        "WHERE run_id=? AND status IN ('pending','leased','running')", (now, run_id))
                elif action == "retry_failed":
                    self._conn.execute(
                        "UPDATE jobs SET status='pending', attempt=0, error='', node_id='', "
                        "lease_until=0, finished_at=0 WHERE run_id=? AND status='failed'", (run_id,))
                    pending = self._conn.execute(
                        "SELECT COUNT(*) AS n FROM jobs WHERE run_id=? AND status='pending'",
                        (run_id,)).fetchone()["n"]
                    if pending and row["status"] in ("done", "cancelled"):
                        self._conn.execute("UPDATE runs SET status='running', updated_at=? WHERE id=?",
                                           (now, run_id))
                else:
                    raise ValueError("未知动作：%s" % action)
                self._refresh_run_status(run_id)
        return self.get_run(run_id)

    def has_active_run(self):
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM runs r JOIN jobs j ON j.run_id=r.id "
                "WHERE r.status='running' AND j.status IN ('pending','leased','running') LIMIT 1"
            ).fetchone()
        return bool(row)

    # ---- jobs ----

    def reclaim_expired(self, now=None):
        now = _now() if now is None else now
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, run_id, attempt, max_attempts FROM jobs "
                "WHERE status IN ('leased','running') AND lease_until < ?", (now,)).fetchall()
            if not rows:
                return 0
            touched = set()
            with self._conn:
                for row in rows:
                    touched.add(row["run_id"])
                    if row["attempt"] >= row["max_attempts"]:
                        self._conn.execute(
                            "UPDATE jobs SET status='failed', error='租约过期（Worker 失联）', "
                            "finished_at=? WHERE id=?", (now, row["id"]))
                    else:
                        self._conn.execute(
                            "UPDATE jobs SET status='pending', node_id='', lease_until=0, "
                            "error='租约过期，重新排队' WHERE id=?", (row["id"],))
                for run_id in touched:
                    self._refresh_run_status(run_id)
        return len(rows)

    def claim_jobs(self, node_id, limit, families, models):
        limit = max(1, min(20, int(limit or 1)))
        families = set(str(x) for x in (families or []))
        models = models if isinstance(models, dict) else {}
        now = _now()
        self.reclaim_expired(now)
        with self._lock:
            rows = self._conn.execute(
                "SELECT j.*, r.template_id AS r_template, r.params_json AS r_params, "
                "r.created_at AS r_created, r.status AS r_status FROM jobs j "
                "JOIN runs r ON r.id=j.run_id WHERE r.status='running' "
                "AND (j.status='pending' OR (j.status='leased' AND j.lease_until < ?)) "
                "AND j.attempt < j.max_attempts ORDER BY r.created_at, j.idx LIMIT 200",
                (now,)).fetchall()
            picked = []
            for row in rows:
                if len(picked) >= limit:
                    break
                if row["r_template"] not in families:
                    continue
                try:
                    params = json.loads(row["r_params"] or "{}")
                except ValueError:
                    params = {}
                allowed = models.get(row["r_template"])
                if isinstance(allowed, list) and params.get("base_model") not in allowed:
                    continue
                picked.append((row, params))
            if not picked:
                return []
            with self._conn:
                for row, _params in picked:
                    self._conn.execute(
                        "UPDATE jobs SET status='leased', node_id=?, lease_until=?, "
                        "attempt=attempt+1, started_at=?, error='' WHERE id=?",
                        (node_id, now + LEASE_TTL, now, row["id"]))
        out = []
        for row, params in picked:
            job = self._row_job(row)
            job["attempt"] = int(row["attempt"]) + 1
            job["status"] = "leased"
            job["node_id"] = node_id
            job["lease_until"] = now + LEASE_TTL
            job["started_at"] = now
            job["template_id"] = row["r_template"]
            job["params"] = params
            out.append(job)
        return out

    def heartbeat(self, job_id, node_id):
        now = _now()
        with self._lock:
            row = self._conn.execute(
                "SELECT j.id, j.run_id, j.status, r.status AS r_status FROM jobs j "
                "JOIN runs r ON r.id=j.run_id WHERE j.id=?", (job_id,)).fetchone()
            if not row:
                return {"ok": False, "run_status": ""}
            with self._conn:
                self._conn.execute(
                    "UPDATE jobs SET lease_until=? WHERE id=? AND node_id=? "
                    "AND status IN ('leased','running')", (now + LEASE_TTL, job_id, node_id))
                self._conn.execute("UPDATE nodes SET last_seen=? WHERE node_id=?",
                                   (now, node_id))
        return {"ok": True, "run_status": row["r_status"]}

    def complete_job(self, job_id, node_id, result):
        result = result if isinstance(result, dict) else {}
        now = _now()
        with self._lock:
            row = self._conn.execute("SELECT run_id FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                return False
            with self._conn:
                self._conn.execute(
                    "UPDATE jobs SET status='done', node_id=?, filename=?, image_sha256=?, "
                    "duration_ms=?, prompt_id=?, width=?, height=?, finished_at=?, error='' "
                    "WHERE id=?",
                    (node_id, str(result.get("filename") or ""),
                     str(result.get("image_sha256") or ""), int(result.get("duration_ms") or 0),
                     str(result.get("prompt_id") or ""), int(result.get("width") or 0),
                     int(result.get("height") or 0), now, job_id))
                self._refresh_run_status(row["run_id"])
        return True

    def fail_job(self, job_id, node_id, error):
        error = str(error or "")[:600]
        now = _now()
        with self._lock:
            row = self._conn.execute(
                "SELECT j.run_id, j.attempt, j.max_attempts, r.status AS r_status FROM jobs j "
                "JOIN runs r ON r.id=j.run_id WHERE j.id=?", (job_id,)).fetchone()
            if not row:
                return False
            with self._conn:
                if row["r_status"] == "cancelled":
                    self._conn.execute(
                        "UPDATE jobs SET status='skipped', error='已取消', finished_at=? WHERE id=?",
                        (now, job_id))
                elif row["attempt"] < row["max_attempts"]:
                    self._conn.execute(
                        "UPDATE jobs SET status='pending', node_id='', lease_until=0, error=? "
                        "WHERE id=?", (error, job_id))
                else:
                    self._conn.execute(
                        "UPDATE jobs SET status='failed', node_id=?, error=?, finished_at=? "
                        "WHERE id=?", (node_id, error, now, job_id))
                self._refresh_run_status(row["run_id"])
        return True

    # ---- marks ----

    def set_mark(self, run_id, lora_key_value, mark, note="", updated_at=None, node_id=""):
        mark = str(mark or "")
        if mark not in MARK_VALUES:
            raise ValueError("mark 只能是 keep / drop / maybe / 空")
        updated_at = float(updated_at if updated_at is not None else _now())
        note = str(note or "")[:500]
        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM marks WHERE run_id=? AND lora_key=?", (run_id, lora_key_value)
            ).fetchone()
            if existing and float(existing["updated_at"]) > updated_at:
                return dict(existing)
            with self._conn:
                self._conn.execute(
                    "INSERT INTO marks(run_id,lora_key,mark,note,updated_at,node_id) "
                    "VALUES(?,?,?,?,?,?) ON CONFLICT(run_id,lora_key) DO UPDATE SET "
                    "mark=excluded.mark, note=excluded.note, updated_at=excluded.updated_at, "
                    "node_id=excluded.node_id",
                    (run_id, lora_key_value, mark, note, updated_at, str(node_id or "")))
        return {"run_id": run_id, "lora_key": lora_key_value, "mark": mark, "note": note,
                "updated_at": updated_at, "node_id": str(node_id or "")}

    def marks(self, run_id):
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM marks WHERE run_id=? ORDER BY updated_at", (run_id,)).fetchall()
        return [dict(r) for r in rows]

    # ---- nodes ----

    def register_node(self, info):
        info = info if isinstance(info, dict) else {}
        node_id = str(info.get("node_id") or "").strip()[:80]
        if not node_id:
            raise ValueError("node_id 不能为空")
        now = _now()
        families = info.get("families") if isinstance(info.get("families"), list) else []
        models = info.get("models") if isinstance(info.get("models"), dict) else {}
        with self._lock:
            with self._conn:
                self._conn.execute(
                    "INSERT INTO nodes(node_id,name,url,version,comfyui,gpu,vram_gb,"
                    "families_json,models_json,has_loras,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(node_id) DO UPDATE SET name=excluded.name, url=excluded.url, "
                    "version=excluded.version, comfyui=excluded.comfyui, gpu=excluded.gpu, "
                    "vram_gb=excluded.vram_gb, families_json=excluded.families_json, "
                    "models_json=excluded.models_json, has_loras=excluded.has_loras, "
                    "last_seen=excluded.last_seen",
                    (node_id, str(info.get("name") or "")[:80], str(info.get("url") or "")[:300],
                     str(info.get("version") or "")[:40], str(info.get("comfyui") or "")[:40],
                     str(info.get("gpu") or "")[:120], float(info.get("vram_gb") or 0),
                     json.dumps([str(x) for x in families][:20], ensure_ascii=False),
                     json.dumps(models, ensure_ascii=False)[:20000],
                     1 if info.get("has_loras") else 0, now))
        return self.list_nodes()

    def list_nodes(self, online_within=45.0):
        now = _now()
        with self._lock:
            rows = self._conn.execute("SELECT * FROM nodes ORDER BY last_seen DESC").fetchall()
        out = []
        for row in rows:
            try:
                families = json.loads(row["families_json"] or "[]")
            except ValueError:
                families = []
            try:
                models = json.loads(row["models_json"] or "{}")
            except ValueError:
                models = {}
            out.append({
                "node_id": row["node_id"], "name": row["name"], "url": row["url"],
                "version": row["version"], "comfyui": row["comfyui"], "gpu": row["gpu"],
                "vram_gb": row["vram_gb"], "families": families, "models": models,
                "has_loras": bool(row["has_loras"]), "last_seen": row["last_seen"],
                "online": (now - float(row["last_seen"] or 0)) <= online_within,
            })
        return out

    # ---- LoRA 测试档案（触发词 / 提示词规范 / 强度覆盖，LWW 合并） ----

    def _row_profile(self, row):
        try:
            data = json.loads(row["data_json"] or "{}")
        except ValueError:
            data = {}
        return {"lora_key": row["lora_key"], "lora_name": row["lora_name"],
                "profile": data if isinstance(data, dict) else {},
                "updated_at": row["updated_at"], "node_id": row["node_id"]}

    def set_profile(self, lora_key, lora_name, profile, updated_at=None, node_id=""):
        key = str(lora_key or "").strip()
        if not key:
            raise ValueError("lora_key 不能为空")
        now = float(updated_at) if updated_at is not None else _now()
        payload = json.dumps(profile if isinstance(profile, dict) else {}, ensure_ascii=False)
        with self._lock:
            row = self._conn.execute("SELECT updated_at FROM profiles WHERE lora_key=?",
                                     (key,)).fetchone()
            if row is not None and float(row["updated_at"] or 0) > now:
                return self.get_profile(key)
            with self._conn:
                self._conn.execute(
                    "INSERT INTO profiles(lora_key,lora_name,data_json,updated_at,node_id) "
                    "VALUES(?,?,?,?,?) ON CONFLICT(lora_key) DO UPDATE SET "
                    "lora_name=excluded.lora_name, data_json=excluded.data_json, "
                    "updated_at=excluded.updated_at, node_id=excluded.node_id",
                    (key, str(lora_name or "")[:400], payload, now, str(node_id or "")[:80]))
        return self.get_profile(key)

    def get_profile(self, lora_key):
        with self._lock:
            row = self._conn.execute("SELECT * FROM profiles WHERE lora_key=?",
                                     (str(lora_key or ""),)).fetchone()
        return self._row_profile(row) if row else None

    def list_profiles(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM profiles ORDER BY updated_at DESC").fetchall()
        return [self._row_profile(row) for row in rows]

    # ---- 自动档案（从侧车提取，节点发布到中转共享，LWW 合并） ----

    def _row_auto(self, row):
        try:
            data = json.loads(row["data_json"] or "{}")
        except ValueError:
            data = {}
        return {"lora_key": row["lora_key"], "lora_name": row["lora_name"],
                "auto": data if isinstance(data, dict) else {},
                "sig_key": row["sig_key"], "cache_v": row["cache_v"],
                "updated_at": row["updated_at"], "node_id": row["node_id"]}

    def set_auto_profile(self, lora_key, lora_name, auto, sig_key="", cache_v=0,
                         updated_at=None, node_id=""):
        key = str(lora_key or "").strip()
        if not key:
            raise ValueError("lora_key 不能为空")
        now = float(updated_at) if updated_at is not None else _now()
        payload = json.dumps(auto if isinstance(auto, dict) else {}, ensure_ascii=False)
        with self._lock:
            row = self._conn.execute("SELECT updated_at FROM auto_profiles WHERE lora_key=?",
                                     (key,)).fetchone()
            if row is not None and float(row["updated_at"] or 0) > now:
                return self.get_auto_profile(key)
            with self._conn:
                self._conn.execute(
                    "INSERT INTO auto_profiles(lora_key,lora_name,data_json,sig_key,cache_v,"
                    "updated_at,node_id) VALUES(?,?,?,?,?,?,?) ON CONFLICT(lora_key) DO UPDATE SET "
                    "lora_name=excluded.lora_name, data_json=excluded.data_json, "
                    "sig_key=excluded.sig_key, cache_v=excluded.cache_v, "
                    "updated_at=excluded.updated_at, node_id=excluded.node_id",
                    (key, str(lora_name or "")[:400], payload, str(sig_key or "")[:400],
                     int(cache_v or 0), now, str(node_id or "")[:80]))
        return self.get_auto_profile(key)

    def get_auto_profile(self, lora_key):
        with self._lock:
            row = self._conn.execute("SELECT * FROM auto_profiles WHERE lora_key=?",
                                     (str(lora_key or ""),)).fetchone()
        return self._row_auto(row) if row else None

    def list_auto_profiles(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM auto_profiles ORDER BY updated_at DESC").fetchall()
        return [self._row_auto(row) for row in rows]

    # ---- files ----

    def result_path(self, run_id, filename):
        return os.path.join(self.results_dir, _safe_name(run_id), _safe_name(filename))

    def lora_cache_path(self, key):
        return os.path.join(self.lora_cache_dir, _safe_name(key) + ".bin")

    def stats(self):
        with self._lock:
            runs = self._conn.execute("SELECT COUNT(*) AS n FROM runs").fetchone()["n"]
            jobs = self._conn.execute(
                "SELECT status, COUNT(*) AS n FROM jobs GROUP BY status").fetchall()
        return {"runs": runs, "jobs": {r["status"]: r["n"] for r in jobs}}


class LocalStore(Store):
    """单机模式：状态落插件状态目录，结果图落 ComfyUI output/cft_test/。"""

    def __init__(self, data_dir=None, output_dir=None, lora_cache_dir=None):
        data_dir = data_dir or _default_data_dir()
        output_dir = output_dir or _default_output_dir()
        super().__init__(os.path.join(data_dir, "test_runs.db"),
                         results_dir=os.path.join(output_dir, "cft_test"),
                         lora_cache_dir=lora_cache_dir or _default_lora_cache_dir())


# ---------------------------------------------------------------- 画廊导出

def gallery_html(detail):
    """把 run 详情渲染成单文件 gallery.html（图片用同目录相对路径 ./<filename>）。"""
    run = detail.get("run") or {}
    jobs = detail.get("jobs") or []
    marks = {m.get("lora_key"): m for m in (detail.get("marks") or [])}
    params = run.get("params") or {}
    rows = []
    order = []
    by_key = {}
    for job in jobs:
        key = job.get("lora_key") or ""
        if key not in by_key:
            by_key[key] = {"lora_key": key, "lora_name": job.get("lora_name") or "",
                           "cells": {}}
            order.append(key)
        by_key[key]["cells"][job.get("prompt_key")] = job
    pos = {k: i for i, k in enumerate(order)}
    order.sort(key=lambda k: (0 if k == "__baseline__" else 1, pos[k]))
    for key in order:
        row = by_key[key]
        mark = (marks.get(key) or {}).get("mark") or ""
        cells = []
        for pkey, label in (("real", "真实版"), ("cartoon", "卡通版")):
            job = row["cells"].get(pkey)
            if job and job.get("status") == "done" and job.get("filename"):
                cells.append('<div class="cell"><img loading="lazy" src="./%s" alt=""><div class="cap">%s</div></div>'
                             % (html.escape(job["filename"]), label))
            else:
                status = (job or {}).get("status") or "pending"
                err = html.escape(str((job or {}).get("error") or ""))
                cells.append('<div class="cell empty"><div class="cap">%s · %s</div><div class="err">%s</div></div>'
                             % (label, html.escape(status), err))
        name = "基线（无 LoRA）" if key == "__baseline__" else (row["lora_name"] or key)
        rows.append('<div class="row%s"><div class="meta"><div class="name">%s</div>'
                    '<div class="mark">%s</div></div>%s</div>'
                    % (" keep" if mark == "keep" else (" drop" if mark == "drop" else ""),
                       html.escape(name), html.escape(mark or "未标记"), "".join(cells)))
    title = html.escape(str(run.get("name") or "批量试跑"))
    summary = html.escape("模板 %s · 底模 %s · seed %s · 强度 %s · %s" % (
        run.get("template_id"), params.get("base_model"), params.get("seed"),
        params.get("strength"), run.get("status")))
    return """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>%s</title><style>
body{margin:0;background:#17171a;color:#e8e8ec;font-family:system-ui,"Microsoft YaHei",sans-serif}
header{padding:14px 18px;border-bottom:1px solid #33333a}
h1{font-size:16px;margin:0 0 4px} .sub{font-size:12px;opacity:.65}
.row{display:flex;align-items:center;gap:10px;padding:10px 18px;border-bottom:1px solid #26262c}
.row.keep{background:rgba(60,180,110,.08)} .row.drop{opacity:.45}
.meta{width:240px;flex:none} .name{font-size:13px;word-break:break-all}
.mark{font-size:11px;opacity:.6;margin-top:4px}
.cell{flex:1;min-width:0} .cell img{width:100%%;max-width:420px;border-radius:6px;display:block}
.cap{font-size:11px;opacity:.6;margin-top:3px} .empty{height:120px;border:1px dashed #3d3d46;
border-radius:6px;display:flex;flex-direction:column;justify-content:center;padding:8px}
.err{font-size:11px;color:#e05252;word-break:break-all}
</style></head><body><header><h1>%s</h1><div class="sub">%s</div></header>%s</body></html>""" % (
        title, title, summary, "".join(rows))
