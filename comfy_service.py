# -*- coding: utf-8 -*-
"""ComfyUI 本机运行时：探测、启动、停止与归属校验。

只管理由本应用启动并记录在 comfy_service.json 的进程；端口被外部进程占用时拒绝启动，
停止前先核对命令行确实指向记录的根目录，避免误杀其他 Python 进程。
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request

import comfy_runtime
import config

STATE_FILE = "comfy_service.json"
MAX_WAIT = 30
HEALTH_TIMEOUT = 2.0


def _state_path():
    return os.path.join(config.APP_DIR, STATE_FILE)


def _load_state():
    try:
        with open(_state_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _save_state(data):
    path = _state_path()
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _url(cfg):
    return str((cfg or {}).get("comfyui_url") or "http://127.0.0.1:8188").rstrip("/")


def _host_port(url):
    raw = str(url or "").split("://", 1)[-1].split("/", 1)[0]
    host, _, port = raw.partition(":")
    return host or "127.0.0.1", int(port or 8188)


def port_open(host, port, timeout=0.3):
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def health(url=None, timeout=HEALTH_TIMEOUT):
    target = str(url or "http://127.0.0.1:8188").rstrip("/") + "/system_stats"
    try:
        with urllib.request.urlopen(target, timeout=timeout) as resp:
            return {"ok": 200 <= int(resp.status) < 300, "status": int(resp.status)}
    except Exception as exc:
        return {"ok": False, "status": 0, "error": str(exc)[:160]}


def find_python(root):
    candidates = [
        os.path.join(root, "python_embeded", "python.exe"),
        os.path.join(root, "python_embedded", "python.exe"),
        os.path.join(root, "venv", "Scripts", "python.exe"),
        os.path.join(root, ".venv", "Scripts", "python.exe"),
        os.path.join(root, "venv", "bin", "python"),
        os.path.join(root, ".venv", "bin", "python"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return sys.executable


def _owns_process(pid, root):
    """确认 pid 的命令行仍指向记录的 ComfyUI 根目录；无法确认时一律拒绝。"""
    try:
        import psutil
        proc = psutil.Process(int(pid))
        cmdline = " ".join(proc.cmdline())
        cwd = proc.cwd()
        root_norm = os.path.normcase(os.path.abspath(root))
        return (os.path.normcase(os.path.abspath(cwd)) == root_norm and
                "main.py" in cmdline.lower())
    except ImportError:
        pass
    except Exception:
        return False
    root_norm = os.path.normcase(os.path.abspath(root))
    if os.name == "nt":
        try:
            script = ("(Get-CimInstance Win32_Process -Filter \"ProcessId=%d\").CommandLine"
                      % int(pid))
            out = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                                 capture_output=True, text=True, timeout=8)
            line = (out.stdout or "").strip()
            return "main.py" in line.lower() and root_norm in os.path.normcase(line)
        except Exception:
            return False
    try:
        with open("/proc/%d/cmdline" % int(pid), "rb") as fh:
            line = fh.read().decode("utf-8", "replace")
        return "main.py" in line.lower() and root_norm in os.path.normcase(line)
    except OSError:
        return False


def log_path(root):
    candidates = [
        os.path.join(root or "", "comfyui.log"),
        os.path.join(root or "", "user", "comfyui.log"),
        os.path.join(root or "", "user", "comfyui.log.1"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return ""


def log_tail(cfg=None, lines=120):
    cfg = cfg or {}
    root = comfy_runtime.discover_root(cfg).get("root") or ""
    path = log_path(root)
    if not path:
        return {"ok": False, "msg": "没有找到 comfyui.log", "path": "", "lines": []}
    try:
        with open(path, "rb") as fh:
            size = os.path.getsize(path)
            if size > 256 * 1024:
                fh.seek(size - 256 * 1024)
            text = fh.read().decode("utf-8", "replace")
    except OSError as exc:
        return {"ok": False, "msg": str(exc)[:200], "path": path, "lines": []}
    tail = text.splitlines()[-max(1, min(500, int(lines or 120))):]
    return {"ok": True, "path": path, "lines": tail}


def status(cfg=None):
    cfg = cfg or {}
    discovered = comfy_runtime.discover_root(cfg)
    root = discovered.get("root") or ""
    url = _url(cfg)
    host, port = _host_port(url)
    state = _load_state()
    managed = bool(state.get("pid") and root and
                   os.path.normcase(os.path.abspath(state.get("root") or "")) ==
                   os.path.normcase(os.path.abspath(root)))
    reachable = health(url).get("ok", False)
    return {
        "ok": True, "root": root, "main": os.path.join(root, "main.py") if root else "",
        "root_found": bool(root and os.path.isfile(os.path.join(root, "main.py"))),
        "python": find_python(root) if root else "",
        "url": url, "host": host, "port": port,
        "port_open": port_open(host, port),
        "reachable": reachable,
        "managed": managed,
        "pid": int(state.get("pid") or 0) if managed else 0,
        "state": state if managed else {},
        "warnings": list(discovered.get("warnings") or []),
    }


def start(cfg=None, confirm=False, wait=15, popen=None, health_fn=None):
    cfg = cfg or {}
    if not confirm:
        return {"ok": False, "need_confirm": True,
                "msg": "启动 ComfyUI 会运行本机程序；确认后才执行"}
    found = status(cfg)
    if not found["root_found"]:
        return {"ok": False, "msg": "没有找到 ComfyUI 根目录（需要 main.py）",
                "warnings": found["warnings"]}
    if found["port_open"]:
        return {"ok": False, "msg": "端口 %s 已被占用；不会启动也不会结束现有进程" % found["port"],
                "port": found["port"]}
    root, port = found["root"], found["port"]
    args = [found["python"], os.path.join(root, "main.py"),
            "--port", str(port), "--listen", "127.0.0.1"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    launcher = popen or subprocess.Popen
    try:
        proc = launcher(args, cwd=root, creationflags=flags,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as exc:
        return {"ok": False, "msg": "启动 ComfyUI 失败：%s" % str(exc)[:200]}
    state = {"pid": int(proc.pid), "root": root, "port": port, "url": found["url"],
             "started_at": int(time.time()), "args": args}
    _save_state(state)
    probe = health_fn or health
    deadline = time.time() + max(1, min(MAX_WAIT, int(wait or 15)))
    last = {}
    while time.time() < deadline:
        last = probe(found["url"])
        if last.get("ok"):
            state["healthy_at"] = int(time.time())
            _save_state(state)
            return {"ok": True, "started": True, "pid": proc.pid, "url": found["url"],
                    "msg": "ComfyUI 已启动并响应健康检查"}
        time.sleep(0.5)
    return {"ok": False, "started": True, "pid": proc.pid, "url": found["url"],
            "msg": "进程已启动，但健康检查未通过；请查看 ComfyUI 日志", "health": last,
            "state": state}


def stop(cfg=None, confirm=False, kill=False):
    cfg = cfg or {}
    if not confirm:
        return {"ok": False, "need_confirm": True,
                "msg": "停止 ComfyUI 会结束本应用启动的进程；确认后才执行"}
    state = _load_state()
    pid = int(state.get("pid") or 0)
    root = str(state.get("root") or "")
    if not pid:
        return {"ok": False, "msg": "没有本应用启动的 ComfyUI 进程记录"}
    current = comfy_runtime.discover_root(cfg)
    if current.get("root") and os.path.normcase(os.path.abspath(current["root"])) != \
            os.path.normcase(os.path.abspath(root)):
        return {"ok": False, "msg": "记录的根目录与当前配置不一致，拒绝停止"}
    if not _owns_process(pid, root):
        return {"ok": False, "msg": "无法确认该进程属于记录的 ComfyUI 根目录，拒绝停止"}
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, timeout=15)
        else:
            os.kill(pid, 9 if kill else 15)
    except Exception as exc:
        return {"ok": False, "msg": "停止失败：%s" % str(exc)[:200], "pid": pid}
    try:
        os.unlink(_state_path())
    except OSError:
        pass
    return {"ok": True, "stopped": True, "pid": pid, "msg": "已停止 ComfyUI"}
