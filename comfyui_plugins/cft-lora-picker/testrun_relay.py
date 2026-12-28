# -*- coding: utf-8 -*-
"""批量试跑：中转服务（RelayServer）与客户端（RelayClient）。

RelayServer.handle() 与传输层解耦：嵌入式（插件路由 /cft/testrun/relay/*）与独立
relay.py（ThreadingHTTPServer）共用同一份逻辑。RelayClient 的方法与 Store 同名，
Worker / Manager 无需区分本地与中转。
"""

import base64
import hashlib
import json
import os
import shutil
import urllib.error
import urllib.parse
import urllib.request

try:
    from .testrun_store import PROTOCOL, _json_bytes, _safe_name, gallery_html
except ImportError:
    from testrun_store import PROTOCOL, _json_bytes, _safe_name, gallery_html


# ---------------------------------------------------------------- 中转服务

class RelayError(RuntimeError):
    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


class RelayServer:
    """中转 HTTP 逻辑（与传输层解耦：handle() 返回 (status, content_type, bytes)）。

    嵌入式：插件路由 /cft/testrun/relay/{tail:.*} 直接调 handle()；
    独立运行：relay.py 用 ThreadingHTTPServer 包一层。
    """

    def __init__(self, store, token="", name="cft-relay", lora_source=None, version="1"):
        self.store = store
        self.token = str(token or "")
        self.name = str(name or "cft-relay")
        self.lora_source = lora_source
        self.version = str(version or "1")

    # ---- 响应 ----

    @staticmethod
    def _json(status, obj):
        return status, "application/json; charset=utf-8", _json_bytes(obj)

    @staticmethod
    def _bytes(status, ctype, data):
        return status, ctype, data

    def _auth_ok(self, headers):
        if not self.token:
            return True
        headers = headers or {}
        got = ""
        for key, value in headers.items():
            if str(key).lower() == "x-cft-token":
                got = str(value or "")
                break
        if not got:
            return False
        return hashlib.sha256(got.encode("utf-8")).digest() == hashlib.sha256(
            self.token.encode("utf-8")).digest()

    def _fetch_lora_from_node(self, node, name_b64, key):
        url = str(node.get("url") or "").rstrip("/")
        if not url:
            raise RelayError("节点没有登记可访问地址（node_url）", 502)
        target = url + "/cft/testrun/lora?p=" + urllib.parse.quote(name_b64)
        headers = {"X-CFT-Token": self.token} if self.token else {}
        req = urllib.request.Request(target, headers=headers)
        cache_path = self.store.lora_cache_path(key)
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        tmp = cache_path + ".%d.part" % os.getpid()
        try:
            with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as fh:
                shutil.copyfileobj(resp, fh, 1 << 20)
            os.replace(tmp, cache_path)
        except Exception as exc:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise RelayError("从节点 %s 拉取 LoRA 失败：%s" % (node.get("name") or node.get("node_id"),
                                                       str(exc)[:160]), 502)
        with open(cache_path, "rb") as fh:
            return fh.read()

    def _lora_bytes(self, key, name_b64, node_id):
        cache_path = self.store.lora_cache_path(key)
        if os.path.isfile(cache_path):
            with open(cache_path, "rb") as fh:
                return fh.read()
        if self.lora_source is not None:
            data = self.lora_source(name_b64)
            if data:
                os.makedirs(os.path.dirname(cache_path), exist_ok=True)
                tmp = cache_path + ".%d.part" % os.getpid()
                with open(tmp, "wb") as fh:
                    fh.write(data)
                os.replace(tmp, cache_path)
                return data
        nodes = self.store.list_nodes()
        order = []
        if node_id:
            order.extend(n for n in nodes if n["node_id"] == node_id)
        order.extend(n for n in nodes if n["node_id"] != node_id and n.get("has_loras"))
        for node in order:
            if not node.get("has_loras") or not node.get("url"):
                continue
            try:
                return self._fetch_lora_from_node(node, name_b64, key)
            except RelayError:
                continue
        raise RelayError("没有可用的 LoRA 来源节点（请确认桌面节点在线且登记了 node_url）", 404)

    # ---- 分发 ----

    def handle(self, method, path, query=None, headers=None, body=b""):
        method = str(method or "GET").upper()
        raw_path = str(path or "/").split("?", 1)[0]
        if raw_path.startswith("/relay"):
            raw_path = raw_path[len("/relay"):]
        if not raw_path.startswith("/"):
            raw_path = "/" + raw_path
        query = query or {}
        body = body if isinstance(body, (bytes, bytearray)) else b""
        try:
            if raw_path == "/hello" and method == "GET":
                return self._json(200, {"ok": True, "name": self.name, "version": self.version,
                                        "protocol": PROTOCOL,
                                        "auth_required": bool(self.token)})
            if not self._auth_ok(headers):
                return self._json(401, {"ok": False, "msg": "token 不匹配"})
            return self._dispatch(method, raw_path, query, body)
        except RelayError as exc:
            return self._json(exc.status or 500, {"ok": False, "msg": str(exc)[:400]})
        except ValueError as exc:
            return self._json(400, {"ok": False, "msg": str(exc)[:400]})
        except Exception as exc:
            return self._json(500, {"ok": False, "msg": "%s: %s" % (type(exc).__name__,
                                                                   str(exc)[:300])})

    def _body_json(self, body):
        if not body:
            return {}
        try:
            data = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            raise ValueError("请求体不是合法 JSON")
        if not isinstance(data, dict):
            raise ValueError("请求体应为 JSON 对象")
        return data

    def _dispatch(self, method, path, query, body):
        parts = [p for p in path.split("/") if p]
        store = self.store

        if method == "GET" and parts == ["nodes"]:
            return self._json(200, {"ok": True, "nodes": store.list_nodes()})
        if method == "POST" and parts == ["nodes", "register"]:
            nodes = store.register_node(self._body_json(body))
            return self._json(200, {"ok": True, "nodes": nodes})

        if parts == ["runs"] and method == "POST":
            detail = store.create_run(self._body_json(body))
            return self._json(200, {"ok": True, "run": detail})
        if parts == ["runs"] and method == "GET":
            limit = int(query.get("limit") or 30)
            return self._json(200, {"ok": True, "runs": store.list_runs(limit)})

        if len(parts) == 2 and parts[0] == "runs" and method == "GET":
            detail = store.get_run(parts[1])
            if not detail:
                return self._json(404, {"ok": False, "msg": "run 不存在"})
            return self._json(200, {"ok": True, **detail})
        if len(parts) == 3 and parts[0] == "runs" and parts[2] == "action" and method == "POST":
            data = self._body_json(body)
            detail = store.run_action(parts[1], data.get("action"))
            if not detail:
                return self._json(404, {"ok": False, "msg": "run 不存在"})
            return self._json(200, {"ok": True, "run": detail})
        if len(parts) == 3 and parts[0] == "runs" and parts[2] == "gallery" and method == "GET":
            detail = store.get_run(parts[1])
            if not detail:
                return self._json(404, {"ok": False, "msg": "run 不存在"})
            return self._bytes(200, "text/html; charset=utf-8",
                               gallery_html(detail).encode("utf-8"))

        if parts == ["jobs", "claim"] and method == "POST":
            data = self._body_json(body)
            jobs = store.claim_jobs(str(data.get("node_id") or ""), int(data.get("limit") or 1),
                                    data.get("families") or [], data.get("models") or {})
            return self._json(200, {"ok": True, "jobs": jobs})
        if len(parts) == 3 and parts[0] == "jobs" and method == "POST":
            data = self._body_json(body)
            node_id = str(data.get("node_id") or "")
            if parts[2] == "heartbeat":
                return self._json(200, {"ok": True, **store.heartbeat(parts[1], node_id)})
            if parts[2] == "complete":
                store.complete_job(parts[1], node_id, data)
                return self._json(200, {"ok": True})
            if parts[2] == "fail":
                store.fail_job(parts[1], node_id, data.get("error") or "")
                return self._json(200, {"ok": True})

        if parts == ["marks"] and method == "POST":
            data = self._body_json(body)
            mark = store.set_mark(str(data.get("run_id") or ""), str(data.get("lora_key") or ""),
                                  data.get("mark") or "", data.get("note") or "",
                                  data.get("updated_at"), data.get("node_id") or "")
            return self._json(200, {"ok": True, "mark": mark})
        if parts == ["marks"] and method == "GET":
            return self._json(200, {"ok": True, "marks": store.marks(str(query.get("run_id") or ""))})

        if parts == ["profiles"] and method == "GET":
            return self._json(200, {"ok": True, "profiles": store.list_profiles()})
        if parts == ["profiles"] and method == "POST":
            data = self._body_json(body)
            row = store.set_profile(data.get("lora_key"), data.get("lora_name"),
                                    data.get("profile") or {}, data.get("updated_at"),
                                    data.get("node_id") or "")
            return self._json(200, {"ok": True, "profile": row})

        if parts == ["auto_profiles"] and method == "GET":
            return self._json(200, {"ok": True, "auto_profiles": store.list_auto_profiles()})
        if parts == ["auto_profiles"] and method == "POST":
            data = self._body_json(body)
            row = store.set_auto_profile(data.get("lora_key"), data.get("lora_name"),
                                         data.get("auto") or {}, data.get("sig_key") or "",
                                         data.get("cache_v") or 0, data.get("updated_at"),
                                         data.get("node_id") or "")
            return self._json(200, {"ok": True, "auto_profile": row})

        if len(parts) == 4 and parts[0] == "files" and parts[1] == "results":
            run_id, filename = _safe_name(parts[2]), _safe_name(parts[3])
            target = store.result_path(run_id, filename)
            if method == "POST":
                os.makedirs(os.path.dirname(target), exist_ok=True)
                tmp = target + ".%d.part" % os.getpid()
                with open(tmp, "wb") as fh:
                    fh.write(body)
                os.replace(tmp, target)
                return self._json(200, {"ok": True, "size": len(body),
                                        "sha256": hashlib.sha256(body).hexdigest()})
            if method == "GET":
                if not os.path.isfile(target):
                    return self._json(404, {"ok": False, "msg": "图片不存在"})
                with open(target, "rb") as fh:
                    return self._bytes(200, "image/png", fh.read())

        if len(parts) == 3 and parts[0] == "files" and parts[1] == "loras" and method == "GET":
            key = _safe_name(parts[2])
            name_b64 = str(query.get("name") or "")
            node_id = str(query.get("node") or "")
            data = self._lora_bytes(key, name_b64, node_id)
            return self._bytes(200, "application/octet-stream", data)

        return self._json(404, {"ok": False, "msg": "未知中转路由：%s %s" % (method, path)})


class RelayClient:
    """插件侧的中转客户端：方法与 Store 同名，Worker/Manager 无需区分本地/中转。"""

    def __init__(self, base_url, token="", timeout=20.0):
        self.base = str(base_url or "").rstrip("/")
        self.token = str(token or "")
        self.timeout = float(timeout or 20.0)

    def _request(self, method, path, body=None, raw=False, timeout=None):
        url = self.base + "/relay" + path
        headers = {"X-CFT-Token": self.token} if self.token else {}
        data = None
        if body is not None:
            if isinstance(body, (bytes, bytearray)):
                data = bytes(body)
                headers["Content-Type"] = "application/octet-stream"
            else:
                data = _json_bytes(body)
                headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                payload = resp.read()
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read(2000).decode("utf-8", "replace")
            except Exception:
                pass
            raise RelayError("中转 %s %s -> HTTP %s %s" % (method, path, exc.code, detail[:300]),
                             exc.code)
        except Exception as exc:
            raise RelayError("中转不可达（%s）：%s" % (self.base, str(exc)[:160]), 0)
        if raw:
            return payload
        try:
            return json.loads(payload.decode("utf-8", "replace"))
        except ValueError:
            raise RelayError("中转 %s %s 返回非 JSON" % (method, path), 502)

    def ping(self):
        return self._request("GET", "/hello", timeout=5.0)

    def register_node(self, info):
        return self._request("POST", "/nodes/register", info).get("nodes") or []

    def list_nodes(self):
        return self._request("GET", "/nodes").get("nodes") or []

    def create_run(self, run):
        return self._request("POST", "/runs", run).get("run")

    def list_runs(self, limit=30):
        return self._request("GET", "/runs?limit=%d" % int(limit)).get("runs") or []

    def get_run(self, run_id):
        try:
            data = self._request("GET", "/runs/" + urllib.parse.quote(str(run_id)))
        except RelayError as exc:
            if exc.status == 404:
                return None
            raise
        data.pop("ok", None)
        return data

    def run_action(self, run_id, action):
        data = self._request("POST", "/runs/%s/action" % urllib.parse.quote(str(run_id)),
                             {"action": action})
        return data.get("run")

    def claim_jobs(self, node_id, limit, families, models):
        data = self._request("POST", "/jobs/claim", {
            "node_id": node_id, "limit": limit, "families": families, "models": models})
        return data.get("jobs") or []

    def heartbeat(self, job_id, node_id):
        return self._request("POST", "/jobs/%s/heartbeat" % urllib.parse.quote(str(job_id)),
                             {"node_id": node_id})

    def complete_job(self, job_id, node_id, result):
        payload = {"node_id": node_id}
        payload.update(result or {})
        return self._request("POST", "/jobs/%s/complete" % urllib.parse.quote(str(job_id)), payload)

    def fail_job(self, job_id, node_id, error):
        return self._request("POST", "/jobs/%s/fail" % urllib.parse.quote(str(job_id)),
                             {"node_id": node_id, "error": error})

    def set_mark(self, run_id, lora_key_value, mark, note="", updated_at=None, node_id=""):
        data = self._request("POST", "/marks", {
            "run_id": run_id, "lora_key": lora_key_value, "mark": mark, "note": note,
            "updated_at": updated_at, "node_id": node_id})
        return data.get("mark")

    def marks(self, run_id):
        return self._request("GET", "/marks?run_id=" + urllib.parse.quote(str(run_id))).get(
            "marks") or []

    def list_profiles(self):
        return self._request("GET", "/profiles").get("profiles") or []

    def set_profile(self, lora_key, lora_name, profile, updated_at=None, node_id=""):
        payload = {"lora_key": lora_key, "lora_name": lora_name, "profile": profile,
                   "node_id": node_id}
        if updated_at is not None:
            payload["updated_at"] = updated_at
        return self._request("POST", "/profiles", payload).get("profile")

    def list_auto_profiles(self):
        return self._request("GET", "/auto_profiles").get("auto_profiles") or []

    def set_auto_profile(self, lora_key, lora_name, auto, sig_key="", cache_v=0,
                         updated_at=None, node_id=""):
        payload = {"lora_key": lora_key, "lora_name": lora_name, "auto": auto,
                   "sig_key": sig_key, "cache_v": cache_v, "node_id": node_id}
        if updated_at is not None:
            payload["updated_at"] = updated_at
        return self._request("POST", "/auto_profiles", payload).get("auto_profile")

    def upload_result(self, run_id, filename, data):
        return self._request("POST", "/files/results/%s/%s" % (
            urllib.parse.quote(str(run_id)), urllib.parse.quote(str(filename))),
            bytes(data), timeout=120.0)

    def fetch_result(self, run_id, filename):
        return self._request("GET", "/files/results/%s/%s" % (
            urllib.parse.quote(str(run_id)), urllib.parse.quote(str(filename))),
            raw=True, timeout=120.0)

    def fetch_lora(self, key, name, node_id):
        query = urllib.parse.urlencode({"name": base64.urlsafe_b64encode(
            str(name).encode("utf-8")).decode("ascii").rstrip("="), "node": node_id or ""})
        return self._request("GET", "/files/loras/%s?%s" % (
            urllib.parse.quote(str(key)), query), raw=True, timeout=300.0)

    def export_gallery(self, run_id):
        return self._request("GET", "/runs/%s/gallery" % urllib.parse.quote(str(run_id)),
                             raw=True).decode("utf-8", "replace")

    def has_active_run(self):
        try:
            return any(r.get("status") == "running" for r in self.list_runs(5))
        except Exception:
            return False
