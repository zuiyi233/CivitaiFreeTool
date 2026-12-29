# -*- coding: utf-8 -*-
"""CFT 社区 Gallery 远端采集节点控制（桌面端，仅标准库）。

边界（2026-12-29 定案）：CFT 只负责采集能力——远端 agent 队列、下载管线、产物包（bundle +
manifest + sha256 + 来源字段）与 SSH 控制；统一图库、跨来源去重、搜索前端和入库归主项目。
本模块只做：派发任务到远端节点、查询状态、把已完成产物包拉回本地「交接目录」并按
bundle.json 逐文件校验；不合并本地清单、不改模型目录、不写图库索引。

交接目录（默认 <APP_DIR>/gallery_remote_inbox，可用 config.gallery_remote_inbox_dir 覆盖）：
  <server_id>/<mid>_<vid>/bundle.json + manifest + 媒体文件   # 校验通过、可供主项目适配器读取
  _failed/<server_id>/<mid>_<vid>/...                          # 校验/传输失败暂存（排查用）
  _staging/...                                                 # 拉取中间目录（完成后清理）

配置（config.gallery_remote_servers，仅配置文件维护）：
  [{"id": "srv-a", "host": "1.2.3.4", "port": 22, "user": "cft",
    "identity_file": "", "remote_data_dir": "/var/lib/cft-gallery",
    "remote_bin": "cft-gallery", "enabled": true}]
"""
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import tarfile
import tempfile
import time

import gallery_agent_store
import gallery_archive

INBOX_DIR_NAME = "gallery_remote_inbox"
SYNC_FILE = "gallery_remote_sync.json"
DISPATCH_FILE = "gallery_remote_dispatch.json"
DEFAULT_REMOTE_DATA_DIR = "/var/lib/cft-gallery"
DEFAULT_REMOTE_BIN = "cft-gallery"
SSH_CONNECT_TIMEOUT = 15
CLI_TIMEOUT_S = 90
TRANSFER_TIMEOUT_S = 3600
_KEY_RE = re.compile(r"^\d+_\d+$")


def _now(now=None):
    return float(time.time() if now is None else now)


def _clip(text, limit):
    return str(text or "").strip()[:limit]


def _load_json(path, default):
    value = gallery_agent_store.read_json_file(path) if path else None
    return default if value is None else value


def inbox_dir(cfg, app_dir=""):
    custom = str((cfg or {}).get("gallery_remote_inbox_dir") or "").strip()
    if custom:
        return os.path.abspath(custom)
    base = str(app_dir or "").strip() or os.getcwd()
    return os.path.abspath(os.path.join(base, INBOX_DIR_NAME))


def normalize_servers(raw):
    """规范化服务器清单：丢弃缺 id/host 或含非法字符的条目；不保留任何密码字段。"""
    out = []
    seen = set()
    if not isinstance(raw, list):
        return out
    for item in raw:
        if not isinstance(item, dict):
            continue
        sid = str(item.get("id") or "").strip()
        host = str(item.get("host") or "").strip()
        user = str(item.get("user") or "cft").strip() or "cft"
        if not sid or not host or sid in seen:
            continue
        if any(ch.isspace() for ch in sid) or any(ch.isspace() for ch in host) or any(ch.isspace() for ch in user):
            continue
        if host.startswith("-") or user.startswith("-") or "@" in host or ":" in host:
            continue
        if any(ord(ch) < 32 for ch in host + user + sid):
            continue
        try:
            port = int(item.get("port") or 22)
        except (TypeError, ValueError, OverflowError):
            port = 22
        if not (1 <= port <= 65535):
            port = 22
        remote_data_dir = str(item.get("remote_data_dir") or DEFAULT_REMOTE_DATA_DIR).strip()
        remote_data_dir = remote_data_dir.rstrip("/") or DEFAULT_REMOTE_DATA_DIR
        remote_bin = str(item.get("remote_bin") or DEFAULT_REMOTE_BIN).strip() or DEFAULT_REMOTE_BIN
        if any(ord(ch) < 32 for ch in remote_data_dir + remote_bin):
            continue
        seen.add(sid)
        out.append({
            "id": sid,
            "host": host,
            "user": user,
            "port": port,
            "identity_file": str(item.get("identity_file") or "").strip(),
            "remote_data_dir": remote_data_dir,
            "remote_bin": remote_bin,
            "enabled": item.get("enabled", True) is not False,
        })
    return out


def _enabled_servers(cfg, servers=None):
    raw = servers if servers is not None else (cfg or {}).get("gallery_remote_servers")
    return [s for s in normalize_servers(raw) if s["enabled"]]


def inbox_keys(inbox):
    """交接目录里已落位（含 bundle.json）的 <mid>_<vid> 集合；忽略 _ / . 开头目录。"""
    out = set()
    try:
        server_dirs = os.listdir(inbox)
    except OSError:
        return out
    for sid in server_dirs:
        if sid.startswith("_") or sid.startswith("."):
            continue
        sdir = os.path.join(inbox, sid)
        if os.path.islink(sdir) or not os.path.isdir(sdir):
            continue
        try:
            keys = os.listdir(sdir)
        except OSError:
            continue
        for key in keys:
            if _KEY_RE.match(key) and os.path.isfile(
                    os.path.join(sdir, key, gallery_agent_store.BUNDLE_NAME)):
                out.add(key)
    return out


def inbox_summary(inbox):
    """交接目录摘要：每个节点已校验落位的包数量与字节数（读 bundle.json，不扫媒体）。"""
    summary = {"dir": inbox, "packages": 0, "bytes": 0, "servers": {}}
    try:
        server_dirs = sorted(os.listdir(inbox))
    except OSError:
        return summary
    for sid in server_dirs:
        if sid.startswith("_") or sid.startswith("."):
            continue
        sdir = os.path.join(inbox, sid)
        if os.path.islink(sdir) or not os.path.isdir(sdir):
            continue
        count = 0
        size = 0
        try:
            keys = os.listdir(sdir)
        except OSError:
            continue
        for key in keys:
            if not _KEY_RE.match(key):
                continue
            bundle = _load_json(os.path.join(sdir, key, gallery_agent_store.BUNDLE_NAME), None)
            if not isinstance(bundle, dict):
                continue
            files = bundle.get("files") if isinstance(bundle.get("files"), list) else []
            count += 1
            size += sum(int(f.get("size") or 0) for f in files if isinstance(f, dict))
        if count:
            summary["servers"][sid] = count
            summary["packages"] += count
            summary["bytes"] += size
    return summary


# ---------------------------------------------------------------- SSH 传输层

def _run_process(argv, input_text=None, timeout=CLI_TIMEOUT_S, stdout_path=None):
    """subprocess 封装（测试可替换）：stdout_path 给定时把 stdout 写入文件（拉取大包不占内存）。"""
    try:
        if stdout_path:
            with open(stdout_path, "wb") as out:
                kwargs = {"stdout": out, "stderr": subprocess.PIPE, "timeout": timeout}
                if input_text is None:
                    kwargs["stdin"] = subprocess.DEVNULL
                else:
                    kwargs["input"] = input_text.encode("utf-8")
                proc = subprocess.run(argv, **kwargs)
            return {"code": proc.returncode, "stdout": "",
                    "stderr": proc.stderr.decode("utf-8", "replace")}
        kwargs = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "timeout": timeout}
        if input_text is None:
            kwargs["stdin"] = subprocess.DEVNULL
        else:
            kwargs["input"] = input_text.encode("utf-8")
        proc = subprocess.run(argv, **kwargs)
        return {"code": proc.returncode,
                "stdout": proc.stdout.decode("utf-8", "replace"),
                "stderr": proc.stderr.decode("utf-8", "replace")}
    except FileNotFoundError:
        return {"code": -1, "stdout": "", "stderr": "找不到 ssh 命令（请安装 OpenSSH 客户端）"}
    except subprocess.TimeoutExpired:
        return {"code": -2, "stdout": "", "stderr": "SSH 命令超时"}
    except OSError as exc:
        return {"code": -3, "stdout": "", "stderr": str(exc)[:200]}


class SshTransport(object):
    """通过系统 ssh 调用远端 `cft-gallery` CLI 与 tar 流；所有方法返回结构化 dict，不抛异常。"""

    def __init__(self, run_process=None, ssh_bin=None):
        self._run_process = run_process or _run_process
        self.ssh_bin = ssh_bin or os.environ.get("CFT_SSH_BIN") or "ssh"

    def _base_argv(self, server):
        argv = [self.ssh_bin,
                "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=accept-new",
                "-o", "ConnectTimeout=%d" % SSH_CONNECT_TIMEOUT]
        if int(server.get("port") or 22) != 22:
            argv += ["-p", str(int(server["port"]))]
        if server.get("identity_file"):
            argv += ["-i", str(server["identity_file"])]
        argv.append("%s@%s" % (server.get("user") or "cft", server.get("host") or ""))
        return argv

    def _remote_cmd(self, server, args):
        binary = server.get("remote_bin") or DEFAULT_REMOTE_BIN
        return shlex.join([binary] + [str(a) for a in args])

    def run_cli(self, server, args, input_text=None, timeout=CLI_TIMEOUT_S):
        argv = self._base_argv(server) + [self._remote_cmd(server, args)]
        res = self._run_process(argv, input_text=input_text, timeout=timeout)
        text = (res.get("stdout") or "").strip()
        data = None
        if text:
            try:
                data = json.loads(text)
            except ValueError:
                data = None
        if not isinstance(data, dict):
            err = _clip(res.get("stderr"), 300) or ("远端返回非 JSON（exit=%s）" % res.get("code"))
            return {"ok": False, "error": err, "code": res.get("code")}
        if res.get("code") not in (0, None) and data.get("ok") is not False:
            data = dict(data)
            data["ok"] = False
            data.setdefault("error", _clip(res.get("stderr"), 300) or ("exit=%s" % res.get("code")))
        return data

    def submit(self, server, tasks):
        payload = json.dumps({"tasks": tasks}, ensure_ascii=False)
        return self.run_cli(server, ["submit", "--json", "-"], input_text=payload)

    def status(self, server):
        return self.run_cli(server, ["status", "--json"])

    def artifacts(self, server):
        return self.run_cli(server, ["artifacts", "--json"])

    def fetch(self, server, key, tar_path, timeout=TRANSFER_TIMEOUT_S):
        if not _KEY_RE.match(str(key or "")):
            return {"ok": False, "error": "非法产物键"}
        data_dir = str(server.get("remote_data_dir") or DEFAULT_REMOTE_DATA_DIR).rstrip("/")
        artifacts_dir = data_dir + "/artifacts"
        cmd = "tar -C %s -cf - %s" % (shlex.quote(artifacts_dir), shlex.quote(str(key)))
        argv = self._base_argv(server) + [cmd]
        res = self._run_process(argv, stdout_path=tar_path, timeout=timeout)
        if res.get("code") != 0:
            err = _clip(res.get("stderr"), 300) or ("tar exit=%s" % res.get("code"))
            return {"ok": False, "error": err}
        return {"ok": True, "error": ""}


# ---------------------------------------------------------------- 解包与校验

def extract_artifact_tar(tar_path, staging_root, key):
    """把 `<key>` 的 tar 安全解到 staging_root/<key>/；只接受 <key>/<文件名> 普通文件，拒绝链接/穿越。"""
    if not _KEY_RE.match(str(key or "")):
        return False, "非法产物键"
    target = os.path.join(staging_root, key)
    os.makedirs(target, exist_ok=True)
    seen = 0
    try:
        with tarfile.open(tar_path, mode="r:*") as tf:
            for member in tf.getmembers():
                if member.isdir():
                    continue
                if not member.isfile():
                    return False, "tar 含非常规文件：%s" % _clip(member.name, 80)
                name = str(member.name or "").replace("\\", "/")
                while name.startswith("./"):
                    name = name[2:]
                parts = name.split("/")
                if len(parts) != 2 or parts[0] != key:
                    return False, "tar 条目不在预期目录：%s" % _clip(member.name, 80)
                base = parts[1]
                if (not base or base in (".", "..") or "/" in base or "\\" in base
                        or "\x00" in base or base.startswith(".")):
                    return False, "tar 含非法文件名：%s" % _clip(member.name, 80)
                dest = os.path.join(target, base)
                if os.path.exists(dest):
                    return False, "tar 含重复文件：%s" % base
                fh = tf.extractfile(member)
                if fh is None:
                    return False, "tar 条目无法读取：%s" % _clip(member.name, 80)
                with open(dest, "wb") as out:
                    shutil.copyfileobj(fh, out, length=1024 * 1024)
                seen += 1
    except (tarfile.TarError, OSError, EOFError) as exc:
        return False, "解包失败：%s" % _clip(str(exc), 120)
    if not seen:
        return False, "tar 为空"
    return True, ""


def verify_artifact(adir, expected_mid=None, expected_vid=None):
    """桌面拉取侧校验：bundle 逐文件 size/sha256 + manifest 与目录一致 + 无多余文件。

    返回 (ok, errors, bundle, manifest)。"""
    errors = list(gallery_agent_store.verify_bundle(adir)[1])
    bundle = _load_json(os.path.join(adir, gallery_agent_store.BUNDLE_NAME), {})
    if not isinstance(bundle, dict):
        bundle = {}
    mid = str(bundle.get("model_id") or "")
    vid = str(bundle.get("version_id") or "")
    if expected_mid is not None and mid != str(expected_mid):
        errors.append("bundle.model_id 与拉取目标不一致")
    if expected_vid is not None and vid != str(expected_vid):
        errors.append("bundle.version_id 与拉取目标不一致")
    manifest_name = str(bundle.get("manifest") or
                        ("m%s_v%s%s" % (mid, vid, gallery_archive.MANIFEST_SUFFIX)))
    manifest = _load_json(os.path.join(adir, manifest_name), None)
    if not isinstance(manifest, dict):
        errors.append("manifest 缺失或无法读取：%s" % manifest_name)
        manifest = {}
    else:
        if str(manifest.get("model_id") or "") != mid or str(manifest.get("version_id") or "") != vid:
            errors.append("manifest 的 model_id/version_id 与 bundle 不一致")
        if manifest.get("v") != 1:
            errors.append("不支持的 manifest 版本：%r" % (manifest.get("v"),))
    listed = set()
    for item in bundle.get("files") or []:
        if isinstance(item, dict):
            listed.add(str(item.get("name") or ""))
    try:
        actual = set(os.listdir(adir))
    except OSError:
        actual = set()
    extra = sorted(n for n in actual - listed - {gallery_agent_store.BUNDLE_NAME} if n)
    if extra:
        errors.append("产物目录含未列入 bundle 的文件：%s" % ", ".join(extra[:3]))
    return (not errors), errors, bundle, manifest


# ---------------------------------------------------------------- 派发 / 拉取 / 状态

def _normalize_task(item):
    if isinstance(item, dict):
        raw_mid, raw_vid = item.get("model_id"), item.get("version_id")
    elif isinstance(item, (list, tuple)) and len(item) == 2:
        raw_mid, raw_vid = item[0], item[1]
    else:
        raise ValueError("任务需要 {model_id, version_id}")
    mid = gallery_agent_store.normalize_id(raw_mid, "model_id")
    vid = gallery_agent_store.normalize_id(raw_vid, "version_id")
    return mid, vid


def _assign_index(key, count):
    digest = hashlib.md5(key.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % max(1, count)


def dispatch(cfg, tasks, *, servers=None, app_dir="", transport=None, now=None):
    """把 (model_id, version_id) 任务按哈希分发到启用的远端节点队列（单模型只进一台）。

    某台提交失败时按顺序改投其余节点（agent 按 (mid, vid) 幂等去重）。返回摘要 dict。"""
    cfg = cfg if isinstance(cfg, dict) else {}
    transport = transport or SshTransport()
    enabled = _enabled_servers(cfg, servers)
    result = {"ok": False, "servers": {}, "submitted": 0, "queued": 0, "skipped": 0,
              "invalid": [], "errors": []}
    if not enabled:
        result["error"] = "未配置远端服务器（config.gallery_remote_servers）"
        return result
    normalized = []
    seen = set()
    for item in tasks or []:
        try:
            mid, vid = _normalize_task(item)
        except ValueError as exc:
            result["invalid"].append({"task": _clip(str(item), 80), "error": str(exc)})
            continue
        key = "%s_%s" % (mid, vid)
        if key in seen:
            continue
        seen.add(key)
        normalized.append({"model_id": mid, "version_id": vid})
    if not normalized:
        result["error"] = "没有可派发的合法任务"
        return result

    batches = {s["id"]: [] for s in enabled}
    for task in normalized:
        key = "%s_%s" % (task["model_id"], task["version_id"])
        batches[enabled[_assign_index(key, len(enabled))]["id"]].append(task)

    server_stats = {s["id"]: {"ok": True, "queued": 0, "skipped": 0, "error": ""} for s in enabled}
    ledger_path = os.path.join(app_dir, DISPATCH_FILE) if app_dir else ""
    ledger = _load_json(ledger_path, {}) if ledger_path else {}
    ledger_tasks = (ledger.get("tasks") if isinstance(ledger, dict)
                    and isinstance(ledger.get("tasks"), dict) else {})
    now_ts = _now(now)
    by_id = {s["id"]: s for s in enabled}
    for sid, batch in batches.items():
        if not batch:
            continue
        remaining = list(batch)
        for cid in [sid] + [s["id"] for s in enabled if s["id"] != sid]:
            if not remaining:
                break
            try:
                res = transport.submit(by_id[cid], remaining)
            except Exception as exc:
                res = {"ok": False, "error": str(exc)[:200]}
            if not res.get("ok"):
                err = _clip(res.get("error") or "提交失败", 200)
                server_stats[cid]["ok"] = False
                server_stats[cid]["error"] = err
                result["errors"].append({"server": cid, "error": err})
                continue
            queued = int(res.get("queued") or 0)
            skipped = int(res.get("skipped") or 0)
            server_stats[cid]["queued"] += queued
            server_stats[cid]["skipped"] += skipped
            for task in remaining:
                ledger_tasks["%s_%s" % (task["model_id"], task["version_id"])] = {
                    "server": cid, "submitted_at": now_ts}
            result["queued"] += queued
            result["skipped"] += skipped
            result["submitted"] += len(remaining)
            remaining = []
        if remaining:
            result["errors"].append({"server": sid, "error": "所有节点均提交失败",
                                     "tasks": len(remaining)})
    if ledger_path:
        try:
            gallery_agent_store.atomic_write_json(
                ledger_path, {"updated_at": now_ts, "tasks": ledger_tasks})
        except OSError as exc:
            result["errors"].append({"server": "", "error": "派发账本写入失败：%s" % _clip(exc, 120)})
    result["servers"] = server_stats
    result["ok"] = bool(result["submitted"] > 0)
    if not result["ok"] and not result.get("error"):
        result["error"] = "没有任务成功提交到远端节点"
    return result


def _move_failed(extract_root, failed_root, sid, key):
    try:
        src = os.path.join(extract_root, key)
        if not os.path.isdir(src):
            src = extract_root
        dest = os.path.join(failed_root, sid, key)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if os.path.isdir(dest):
            shutil.rmtree(dest, ignore_errors=True)
        if os.path.isdir(src):
            os.replace(src, dest)
    except OSError:
        pass


def _pull_one(transport, server, mid, vid, key, inbox, staging_root, failed_root,
              expected_bundle_sha, now_ts):
    sid = server["id"]
    os.makedirs(staging_root, exist_ok=True)
    staging = tempfile.mkdtemp(prefix="%s-%s-" % (sid, key), dir=staging_root)
    try:
        tar_path = os.path.join(staging, key + ".tar")
        extract_root = os.path.join(staging, "x")
        os.makedirs(extract_root, exist_ok=True)
        try:
            res = transport.fetch(server, key, tar_path)
        except Exception as exc:
            res = {"ok": False, "error": str(exc)[:200]}
        if not res.get("ok"):
            return False, _clip(res.get("error") or "拉取失败", 200)
        ok, error = extract_artifact_tar(tar_path, extract_root, key)
        if not ok:
            _move_failed(extract_root, failed_root, sid, key)
            return False, error
        adir = os.path.join(extract_root, key)
        ok, errors, bundle, manifest = verify_artifact(adir, expected_mid=mid, expected_vid=vid)
        if not ok:
            _move_failed(extract_root, failed_root, sid, key)
            return False, "; ".join(errors[:3])[:240]
        bundle_path = os.path.join(adir, gallery_agent_store.BUNDLE_NAME)
        local_sha = gallery_agent_store.sha256_file(bundle_path)
        if expected_bundle_sha and local_sha != expected_bundle_sha:
            _move_failed(extract_root, failed_root, sid, key)
            return False, "bundle_sha256 与远端列表不一致"
        target = os.path.join(inbox, sid, key)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if os.path.isdir(target) and not os.path.islink(target):
            shutil.rmtree(target)
        elif os.path.lexists(target):
            os.unlink(target)
        os.replace(adir, target)
        files = bundle.get("files") if isinstance(bundle.get("files"), list) else []
        items = manifest.get("items") if isinstance(manifest.get("items"), list) else []
        return True, {
            "bundle_sha256": local_sha,
            "synced_at": now_ts,
            "files": len(files),
            "bytes": sum(int(f.get("size") or 0) for f in files if isinstance(f, dict)),
            "item_count": len(items),
            "contract_version": bundle.get("contract_version"),
        }
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def pull(cfg, *, servers=None, app_dir="", transport=None, limit=0, now=None):
    """拉取远端已完成产物到交接目录并逐文件校验；幂等（按 bundle_sha256 游标跳过已同步包）。"""
    cfg = cfg if isinstance(cfg, dict) else {}
    transport = transport or SshTransport()
    enabled = _enabled_servers(cfg, servers)
    inbox = inbox_dir(cfg, app_dir)
    result = {"ok": False, "inbox": inbox, "pulled": [], "skipped": 0, "failed": [],
              "servers": {}}
    if not enabled:
        result["error"] = "未配置远端服务器（config.gallery_remote_servers）"
        return result
    try:
        limit = int(limit or 0)
    except (TypeError, ValueError):
        limit = 0
    sync_path = os.path.join(app_dir, SYNC_FILE) if app_dir else ""
    state = _load_json(sync_path, {}) if sync_path else {}
    state = state if isinstance(state, dict) else {}
    state_servers = state.get("servers") if isinstance(state.get("servers"), dict) else {}
    now_ts = _now(now)
    staging_root = os.path.join(inbox, "_staging")
    failed_root = os.path.join(inbox, "_failed")
    os.makedirs(inbox, exist_ok=True)

    pulled_count = 0
    for server in enabled:
        sid = server["id"]
        info = {"ok": True, "pulled": 0, "skipped": 0, "error": ""}
        result["servers"][sid] = info
        try:
            res = transport.artifacts(server)
        except Exception as exc:
            res = {"ok": False, "error": str(exc)[:200]}
        if not res.get("ok"):
            info["ok"] = False
            info["error"] = _clip(res.get("error") or "读取远端产物列表失败", 200)
            result["failed"].append({"server": sid, "key": "", "error": info["error"]})
            continue
        artifacts = res.get("artifacts") if isinstance(res.get("artifacts"), list) else []
        cur = state_servers.get(sid) if isinstance(state_servers.get(sid), dict) else {}
        cur_artifacts = cur.get("artifacts") if isinstance(cur.get("artifacts"), dict) else {}
        for art in artifacts:
            if not isinstance(art, dict):
                continue
            try:
                mid = gallery_agent_store.normalize_id(art.get("model_id"), "model_id")
                vid = gallery_agent_store.normalize_id(art.get("version_id"), "version_id")
            except ValueError:
                continue
            key = "%s_%s" % (mid, vid)
            bundle_sha = str(art.get("bundle_sha256") or "")
            target = os.path.join(inbox, sid, key)
            recorded = cur_artifacts.get(key) if isinstance(cur_artifacts.get(key), dict) else {}
            if (bundle_sha and recorded.get("bundle_sha256") == bundle_sha
                    and os.path.isfile(os.path.join(target, gallery_agent_store.BUNDLE_NAME))):
                info["skipped"] += 1
                result["skipped"] += 1
                continue
            if limit > 0 and pulled_count >= limit:
                continue
            pulled_count += 1
            ok, entry = _pull_one(transport, server, mid, vid, key, inbox, staging_root,
                                  failed_root, bundle_sha, now_ts)
            if not ok:
                info["ok"] = False
                info["error"] = entry
                result["failed"].append({"server": sid, "key": key, "error": entry})
                continue
            info["pulled"] += 1
            cur_artifacts[key] = entry
            state_servers[sid] = {"artifacts": cur_artifacts, "updated_at": now_ts}
            state["servers"] = state_servers
            result["pulled"].append({"server": sid, "key": key, "path": target,
                                     "files": entry["files"], "bytes": entry["bytes"],
                                     "item_count": entry["item_count"]})
            if sync_path:
                try:
                    gallery_agent_store.atomic_write_json(sync_path, state)
                except OSError as exc:
                    result["failed"].append({"server": sid, "key": key,
                                             "error": "同步游标写入失败：%s" % _clip(exc, 120)})
    if sync_path and not os.path.isfile(sync_path):
        try:
            gallery_agent_store.atomic_write_json(sync_path, {"servers": state_servers, "updated_at": now_ts})
        except OSError:
            pass
    result["ok"] = any(v.get("ok") for v in result["servers"].values())
    if not result["ok"] and not result.get("error"):
        result["error"] = "所有远端节点均拉取失败"
    return result


def status(cfg, *, servers=None, app_dir="", transport=None):
    """查询启用节点的状态 + 交接目录摘要（只读，不派发不拉取）。"""
    cfg = cfg if isinstance(cfg, dict) else {}
    transport = transport or SshTransport()
    enabled = _enabled_servers(cfg, servers)
    inbox = inbox_dir(cfg, app_dir)
    out = {"ok": True, "inbox": inbox_summary(inbox), "servers": []}
    for server in enabled:
        sid = server["id"]
        try:
            res = transport.status(server)
        except Exception as exc:
            res = {"ok": False, "error": str(exc)[:200]}
        row = {"id": sid, "host": server["host"], "user": server["user"], "port": server["port"],
               "ok": bool(res.get("ok"))}
        if res.get("ok"):
            for name in ("server_id", "version", "running", "current", "pending", "done",
                         "failed", "cancelled", "disk_free_gb", "paused_disk", "last_error",
                         "updated_at"):
                if name in res:
                    row[name] = res[name]
        else:
            row["error"] = _clip(res.get("error") or "查询失败", 200)
        out["servers"].append(row)
    return out
