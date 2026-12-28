# -*- coding: utf-8 -*-
"""批量试跑：插件侧管理器（Manager）与对外门面。

Manager 负责：设置读写、能力探测（/object_info）、创建 run、Worker 线程、结果读取/同步/导出、
嵌入式中转。Store / RelayServer / RelayClient / Worker 分别在 testrun_store / testrun_relay /
testrun_worker，这里统一再导出，调用方只 import testrun 即可。
"""

import base64
import json
import os
import re
import socket
import threading
import time
import urllib.parse
import urllib.request
import uuid

try:
    from . import state, testrun_templates, testrun_profiles as _profiles, testrun_store as _store
    from .testrun_store import (AUTOSTART, JOB_TERMINAL, LEASE_TTL, MARK_VALUES, MAX_ATTEMPTS,
                                MAX_LORAS, POLL_INTERVAL, PROMPT_KEYS, PROTOCOL, RUN_STATUSES,
                                LocalStore, Store, _comfy_port, _lan_ip, _now, _safe_name,
                                ensure_lora_cache_registered, gallery_html, job_filename,
                                lora_key)
    from .testrun_relay import RelayClient, RelayError, RelayServer
    from .testrun_worker import Worker
except ImportError:  # 顶层导入（relay.py 独立运行 / 测试脚本）
    import state
    import testrun_templates
    import testrun_profiles as _profiles
    import testrun_store as _store
    from testrun_store import (AUTOSTART, JOB_TERMINAL, LEASE_TTL, MARK_VALUES, MAX_ATTEMPTS,
                               MAX_LORAS, POLL_INTERVAL, PROMPT_KEYS, PROTOCOL, RUN_STATUSES,
                               LocalStore, Store, _comfy_port, _lan_ip, _now, _safe_name,
                               ensure_lora_cache_registered, gallery_html, job_filename,
                               lora_key)
    from testrun_relay import RelayClient, RelayError, RelayServer
    from testrun_worker import Worker


# ---------------------------------------------------------------- 自动档案缓存（按条目签名）

_PROFILE_CACHE = {"loaded": False, "path": "", "entries": {}}
_PROFILE_CACHE_LOCK = threading.RLock()
_PROFILE_CACHE_MAX = 5000


def _profile_cache_path():
    try:
        return os.path.join(state.data_dir(), "profile_cache.json")
    except Exception:
        return os.path.join(os.path.dirname(__file__), "data", "profile_cache.json")


def _ensure_profile_cache():
    """调用方持有 _PROFILE_CACHE_LOCK；返回共享的 entries 字典（路径或版本变化时重载）。"""
    path = _profile_cache_path()
    if _PROFILE_CACHE["loaded"] and _PROFILE_CACHE.get("path") == path:
        return _PROFILE_CACHE["entries"]
    _PROFILE_CACHE["loaded"] = True
    _PROFILE_CACHE["path"] = path
    _PROFILE_CACHE["entries"] = {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = None
    if (isinstance(data, dict) and data.get("v") == _profiles.CACHE_VERSION
            and data.get("tpl") == testrun_templates.TEMPLATE_VERSION
            and isinstance(data.get("entries"), dict)):
        _PROFILE_CACHE["entries"] = data["entries"]
    return _PROFILE_CACHE["entries"]


def _save_profile_cache(entries):
    path = _profile_cache_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = "%s.%d.tmp" % (path, os.getpid())
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"v": _profiles.CACHE_VERSION,
                       "tpl": testrun_templates.TEMPLATE_VERSION,
                       "entries": entries}, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass


def _prune_profile_cache(entries):
    if len(entries) <= _PROFILE_CACHE_MAX:
        return
    for old in list(entries)[:len(entries) - _PROFILE_CACHE_MAX]:
        entries.pop(old, None)


def _auto_has_info(auto):
    auto = auto if isinstance(auto, dict) else {}
    return bool(auto.get("trigger") or auto.get("trigger_source") == "none"
                or auto.get("strength") is not None or auto.get("example_prompt"))


# ---------------------------------------------------------------- Manager（插件侧）

class Manager:
    """插件侧单例：设置、能力探测、创建 run、Worker 线程、结果读取与导出。"""

    def __init__(self):
        self._lock = threading.RLock()
        self._local = None
        self._relay = None
        self._relay_key = None
        self._embedded = None
        self._embedded_key = None
        self._worker = None
        self._worker_key = None
        self._thread = None
        self._stop = None
        self._caps = None
        self._caps_at = 0.0
        self._node = None

    # ---- 设置 ----

    def settings(self):
        cfg = state.config()
        return {
            "testrun_relay_url": str(cfg.get("testrun_relay_url") or "").strip().rstrip("/"),
            "testrun_relay_token": str(cfg.get("testrun_relay_token") or ""),
            "testrun_node_name": str(cfg.get("testrun_node_name") or "").strip(),
            "testrun_node_url": str(cfg.get("testrun_node_url") or "").strip().rstrip("/"),
            "testrun_worker_enabled": bool(cfg.get("testrun_worker_enabled", True)),
            "testrun_yield_to_manual": bool(cfg.get("testrun_yield_to_manual", True)),
            "testrun_lora_cache_gb": int(cfg.get("testrun_lora_cache_gb") or 50),
        }

    def update_settings(self, patch):
        allowed = {}
        for key in ("testrun_relay_url", "testrun_relay_token", "testrun_node_name",
                    "testrun_node_url", "testrun_worker_enabled", "testrun_yield_to_manual",
                    "testrun_lora_cache_gb"):
            if isinstance(patch, dict) and key in patch:
                allowed[key] = patch[key]
        state.update_config(allowed)
        self.restart_worker()
        return self.settings()

    # ---- 存储 ----

    def local_store(self):
        with self._lock:
            if self._local is None:
                self._local = LocalStore()
            return self._local

    def store(self):
        st = self.settings()
        url = st["testrun_relay_url"]
        if not url:
            return self.local_store()
        key = (url, st["testrun_relay_token"])
        with self._lock:
            if self._relay is None or self._relay_key != key:
                self._relay = RelayClient(url, st["testrun_relay_token"])
                self._relay_key = key
            return self._relay

    def relay_server(self):
        """嵌入式中转（寄生在插件路由上）：token 取设置里的中转 token。"""
        st = self.settings()
        token = st["testrun_relay_token"]
        with self._lock:
            if getattr(self, "_embedded", None) is None or getattr(self, "_embedded_key", None) != token:
                self._embedded_key = token
                self._embedded = RelayServer(self.local_store(), token=token, name="cft-embedded",
                                             lora_source=self._local_lora_bytes)
            return self._embedded

    def _local_lora_bytes(self, name_b64):
        try:
            rel = base64.urlsafe_b64decode(str(name_b64) + "=" * (-len(str(name_b64)) % 4)).decode(
                "utf-8", "replace")
        except Exception:
            return None
        try:
            from . import scanner
            full = scanner.resolve(rel)
        except Exception:
            full = None
        if not full:
            return None
        try:
            with open(full, "rb") as fh:
                return fh.read()
        except OSError:
            return None

    # ---- 节点身份与能力 ----

    def node_id(self):
        with self._lock:
            if self._node is None:
                port = str(_comfy_port())
                data = state.load("testrun_node.json", {}) or {}
                ids = dict(data.get("ids") or {}) if isinstance(data.get("ids"), dict) else {}
                nid = str(ids.get(port) or "")
                if not nid:
                    legacy = str(data.get("id") or "")
                    if legacy and port == "8188" and "8188" not in ids:
                        nid = legacy
                    else:
                        host = re.sub(r"[^0-9A-Za-z_-]+", "-", socket.gethostname().split(".")[0])[:20]
                        nid = "%s-%s" % (host or "node", uuid.uuid4().hex[:6])
                    fresh = state.load("testrun_node.json", {}) or {}
                    merged = dict(fresh.get("ids") or {}) if isinstance(fresh.get("ids"), dict) else {}
                    merged[port] = nid
                    state.save("testrun_node.json", {"ids": merged,
                                                     "id": legacy or str(fresh.get("id") or nid)})
                self._node = nid
            return self._node

    def node_name(self):
        name = self.settings()["testrun_node_name"]
        if name:
            return name
        host = socket.gethostname().split(".")[0]
        port = _comfy_port()
        return host if port == 8188 else "%s-%d" % (host, port)

    def node_url(self):
        url = self.settings()["testrun_node_url"]
        if url:
            return url
        return "http://%s:%d" % (_lan_ip(), _comfy_port())

    def comfy_base(self):
        return "http://127.0.0.1:%d" % _comfy_port()

    def _get_json(self, url, timeout=5.0):
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))

    def capabilities(self, force=False):
        now = _now()
        with self._lock:
            if not force and self._caps is not None and now - self._caps_at < 60.0:
                return self._caps
        base = self.comfy_base()
        available = {"unet": [], "ckpt": [], "clip": [], "vae": []}

        def enum(node, field):
            try:
                data = self._get_json(base + "/object_info/" + node)
                info = (data or {}).get(node) or {}
                spec = ((info.get("input") or {}).get("required") or {}).get(field) or []
                if spec and isinstance(spec[0], list):
                    return [str(x) for x in spec[0]]
            except Exception:
                pass
            return []

        available["unet"] = enum("UNETLoader", "unet_name")
        available["ckpt"] = enum("CheckpointLoaderSimple", "ckpt_name")
        available["clip"] = enum("CLIPLoader", "clip_name")
        available["vae"] = enum("VAELoader", "vae_name")
        available["loras"] = enum("LoraLoader", "lora_name")
        has_stack = False
        try:
            data = self._get_json(base + "/object_info/CftLoraStack")
            has_stack = bool((data or {}).get("CftLoraStack"))
        except Exception:
            has_stack = False
        families = testrun_templates.supported_ids() if has_stack else []
        models = {}
        for tid in families:
            tpl = testrun_templates.get(tid)
            models[tid] = list(available["ckpt"] if tpl["loader"] == "checkpoint"
                               else available["unet"])
        gpu, vram, comfyui = "", 0.0, ""
        try:
            stats = self._get_json(base + "/system_stats")
            devices = stats.get("devices") or []
            if devices:
                gpu = str(devices[0].get("name") or "")
                vram = round(float(devices[0].get("vram_total") or 0) / 1e9, 1)
            comfyui = str((stats.get("system") or {}).get("comfyui_version") or "")
        except Exception:
            pass
        caps = {"families": families, "models": models, "available": available,
                "has_stack": has_stack, "gpu": gpu, "vram_gb": vram, "comfyui": comfyui}
        with self._lock:
            self._caps = caps
            self._caps_at = now
        return caps

    def register_node(self):
        caps = self.capabilities()
        try:
            from . import VERSION as version
        except Exception:
            version = ""
        info = {
            "node_id": self.node_id(), "name": self.node_name(), "url": self.node_url(),
            "version": version, "comfyui": caps.get("comfyui") or "",
            "gpu": caps.get("gpu") or "", "vram_gb": caps.get("vram_gb") or 0,
            "families": caps.get("families") or [], "models": caps.get("models") or {},
            "has_loras": True,
        }
        return self.store().register_node(info)

    # ---- Worker 线程 ----

    def _worker_obj(self):
        st = self.settings()
        store = self.store()
        key = (st["testrun_relay_url"], st["testrun_relay_token"], self.node_id(),
               st["testrun_yield_to_manual"], st["testrun_lora_cache_gb"])
        with self._lock:
            if self._worker is None or self._worker_key != key:
                output_dir = _store._default_output_dir()
                results_dir = os.path.join(output_dir, "cft_test")
                cache_dir = _store._default_lora_cache_dir()
                self._worker = Worker(
                    store, self.comfy_base(), self.node_id(), self.node_name(),
                    output_dir=output_dir, results_dir=results_dir, lora_cache_dir=cache_dir,
                    yield_to_manual=st["testrun_yield_to_manual"],
                    lora_lookup=self._lora_lookup,
                    capabilities_fn=self._worker_caps,
                    lora_cache_gb=st["testrun_lora_cache_gb"],
                    log=lambda msg: state.record_error("testrun-worker", msg))
                self._worker_key = key
            return self._worker

    def _worker_caps(self):
        caps = self.capabilities()
        return {"families": caps.get("families") or [], "models": caps.get("models") or {}}

    @staticmethod
    def _lora_lookup(name):
        try:
            import folder_paths
            return folder_paths.get_full_path("loras", name)
        except Exception:
            return None

    def autostart(self):
        """插件加载时调用：中转模式直接起 Worker；本地模式只在有未完成批次时起。"""
        if not _store.AUTOSTART or os.environ.get("CFT_TESTRUN_DISABLE_WORKER") == "1":
            return
        if self.settings()["testrun_relay_url"]:
            self.start_worker()
            return
        db = os.path.join(_store._default_data_dir(), "test_runs.db")
        if not os.path.isfile(db):
            return
        try:
            if self.local_store().has_active_run():
                self.start_worker()
        except Exception:
            pass

    def start_worker(self):
        if not _store.AUTOSTART or os.environ.get("CFT_TESTRUN_DISABLE_WORKER") == "1":
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            stop = threading.Event()
            self._stop = stop
            thread = threading.Thread(target=self._worker_loop, args=(stop,),
                                      name="cft-testrun-worker", daemon=True)
            self._thread = thread
            thread.start()

    def stop_worker(self):
        with self._lock:
            if self._stop is not None:
                self._stop.set()
            self._thread = None
            self._stop = None

    def restart_worker(self):
        self.stop_worker()
        with self._lock:
            self._worker = None
            self._worker_key = None
        self.start_worker()

    def _worker_loop(self, stop):
        last_reg = 0.0
        while not stop.is_set():
            try:
                st = self.settings()
                if st["testrun_worker_enabled"]:
                    now = _now()
                    if now - last_reg >= 15.0:
                        try:
                            self.register_node()
                        except Exception as exc:
                            state.record_error("testrun-register", exc)
                        last_reg = now
                    store = self.store()
                    if isinstance(store, RelayClient) or store.has_active_run():
                        self._worker_obj().tick()
            except Exception as exc:
                state.record_error("testrun-loop", exc)
            stop.wait(2.0)

    # ---- run 生命周期 ----

    def _infer_template(self, loras):
        try:
            from . import scanner
        except Exception:
            return ""
        counts = {}
        for name in loras:
            entry = scanner.entry_for(name) or {}
            tid = testrun_templates.match_family(entry.get("base") or "")
            if tid:
                counts[tid] = counts.get(tid, 0) + 1
        if not counts:
            return ""
        return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]

    def create_run(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("请求体应为 JSON 对象")
        raw_loras = payload.get("loras")
        if not isinstance(raw_loras, list) or not raw_loras:
            raise ValueError("loras 不能为空：请先选择要测试的 LoRA")
        loras = []
        seen = set()
        for item in raw_loras:
            name = str(item or "").strip()
            if name and name not in seen:
                seen.add(name)
                loras.append(name)
        if not loras:
            raise ValueError("loras 不能为空")
        if len(loras) > MAX_LORAS:
            raise ValueError("一次最多 %d 个 LoRA（当前 %d）" % (MAX_LORAS, len(loras)))
        try:
            from . import scanner
            missing = [n for n in loras if not scanner.resolve(n)]
        except Exception:
            missing = []
        if missing:
            raise ValueError("找不到 %d 个 LoRA 文件：%s" % (len(missing), "；".join(missing[:5])))

        template_id = str(payload.get("template_id") or "").strip() or self._infer_template(loras)
        if not template_id:
            raise ValueError("无法从侧车判断模型家族，请选择模板（template_id）")
        tpl = testrun_templates.get(template_id)
        if not tpl:
            raise ValueError("未知模板：%s" % template_id)
        if not tpl.get("supported"):
            raise ValueError("模板 %s 不支持批量出图：%s" % (template_id, tpl.get("reason") or ""))

        caps = self.capabilities()
        available = caps.get("available") or {}
        base_model = str(payload.get("base_model") or "").strip() or testrun_templates.pick_model(
            template_id, available)
        if not base_model:
            raise ValueError("没有可用的底模（模板 %s），请手动选择 base_model" % template_id)
        model_list = available.get("ckpt" if tpl["loader"] == "checkpoint" else "unet") or []
        if model_list and base_model not in model_list:
            raise ValueError("底模不在 ComfyUI 可用列表：%s" % base_model)
        clip_name = testrun_templates.pick_clip(template_id, available,
                                             str(payload.get("clip_name") or "").strip())
        vae_name = testrun_templates.pick_vae(template_id, available,
                                           str(payload.get("vae_name") or "").strip())
        if tpl["loader"] != "checkpoint":
            if not clip_name:
                raise ValueError("没有可用的文本编码器（模板 %s），请手动选择 clip_name" % template_id)
            if not vae_name:
                raise ValueError("没有可用的 VAE（模板 %s），请手动选择 vae_name" % template_id)

        accel = testrun_templates.resolve_accel(template_id, base_model, available)
        accel_lora = str(accel.get("lora") or "")
        if accel_lora and accel_lora in loras:
            accel_lora = ""  # 正在测试加速 LoRA 本身：不再重复挂载
        defaults = testrun_templates.default_params(template_id, available, base_model)
        default_prompts = testrun_templates.default_prompts(template_id, available, base_model)
        raw_prompts = payload.get("prompts") if isinstance(payload.get("prompts"), dict) else {}
        prompts = {}
        for key in PROMPT_KEYS:
            text = str(raw_prompts.get(key) if raw_prompts.get(key) is not None
                       else default_prompts.get(key) or "").strip()
            if not text:
                raise ValueError("提示词不能为空：%s" % key)
            prompts[key] = text
        negative = (str(payload.get("negative")) if payload.get("negative") is not None
                    else testrun_templates.default_negative(template_id, available, base_model))

        def _int(key, default, low, high):
            try:
                value = int(payload.get(key, default))
            except (TypeError, ValueError):
                value = int(default)
            return max(low, min(high, value))

        def _float(key, default, low, high):
            try:
                value = float(payload.get(key, default))
            except (TypeError, ValueError):
                value = float(default)
            return max(low, min(high, value))

        seed = _int("seed", 20261228, 0, 2 ** 31 - 1)
        strength = _float("strength", defaults.get("strength", 0.8), -5.0, 5.0)
        width = _int("width", defaults.get("width", 1024), 64, 4096)
        height = _int("height", defaults.get("height", 1024), 64, 4096)
        width -= width % 16
        height -= height % 16
        params = {
            "base_model": base_model, "clip_name": clip_name, "vae_name": vae_name,
            "prompts": prompts, "negative": negative, "seed": seed, "strength": strength,
            "steps": _int("steps", defaults.get("steps", 20), 1, 200),
            "cfg": _float("cfg", defaults.get("cfg", 1.0), 0.0, 30.0),
            "sampler": str(payload.get("sampler") or defaults.get("sampler") or "euler")[:40],
            "scheduler": str(payload.get("scheduler") or defaults.get("scheduler") or "simple")[:40],
            "width": width, "height": height,
            "resolution": _int("resolution", defaults.get("resolution", 1024), 64, 4096),
            "accel": {"accelerated": bool(accel.get("accelerated")),
                      "kind": str(accel.get("kind") or "none"),
                      "label": str(accel.get("label") or ""),
                      "lora": accel_lora,
                      "strength": float(accel.get("strength") or 0.0) if accel_lora else 0.0},
        }
        if accel_lora:
            params["accel_lora"] = {"name": accel_lora,
                                    "strength": float(accel.get("strength") or 1.0)}
        include_baseline = payload.get("include_baseline", True)
        include_baseline = include_baseline if isinstance(include_baseline, bool) else True
        use_profiles = payload.get("use_profiles", True)
        use_profiles = use_profiles if isinstance(use_profiles, bool) else True
        params["use_profiles"] = use_profiles
        profiles = self.profiles_for(loras) if use_profiles else {}

        jobs = []
        for name in loras:
            key = lora_key(name)
            prof = profiles.get(key) or {}
            trigger = str(prof.get("trigger") or "") if use_profiles else ""
            trigger_mode = str(prof.get("trigger_mode") or "prepend") if use_profiles else "off"
            job_strength = strength
            if use_profiles and prof.get("strength") is not None:
                job_strength = float(prof["strength"])
            job_clip = None
            if use_profiles and prof.get("strength_clip") is not None:
                job_clip = float(prof["strength_clip"])
            extra_neg = str(prof.get("negative") or "").strip() if use_profiles else ""
            job_negative = ", ".join(x for x in (negative.strip(), extra_neg) if x)
            for idx, pkey in enumerate(PROMPT_KEYS):
                custom = ""
                if use_profiles:
                    custom = str(prof.get("prompt_real" if pkey == "real" else "prompt_cartoon") or "")
                prompt = _profiles.assemble_prompt(prompts.get(pkey) or "", trigger,
                                                   trigger_mode, custom)
                jobs.append({"lora_name": name, "lora_key": key, "prompt_key": pkey,
                             "prompt_idx": idx, "seed": seed, "strength": job_strength,
                             "strength_clip": job_clip, "prompt": prompt,
                             "negative": job_negative,
                             "filename": job_filename(name, pkey, seed)})
        if include_baseline:
            for idx, pkey in enumerate(PROMPT_KEYS):
                jobs.append({"lora_name": "", "lora_key": "__baseline__", "prompt_key": pkey,
                             "prompt_idx": idx, "seed": seed, "strength": strength,
                             "prompt": prompts.get(pkey) or "", "negative": negative.strip(),
                             "filename": job_filename("", pkey, seed)})
        run = {
            "id": time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6],
            "name": str(payload.get("name") or "").strip()[:120] or (
                "%s · %d 个 LoRA" % (tpl["label"], len(loras))),
            "template_id": template_id, "template_version": testrun_templates.TEMPLATE_VERSION,
            "params": params, "created_by": self.node_id(), "jobs": jobs,
        }
        detail = self.store().create_run(run)
        self.start_worker()
        return self.run_detail(detail["run"]["id"])

    def list_runs(self, limit=30):
        return self.store().list_runs(limit)

    def run_detail(self, run_id):
        detail = self.store().get_run(run_id)
        if not detail:
            return None
        run = detail["run"]
        tpl = testrun_templates.get(run.get("template_id")) or {}
        run["template_label"] = tpl.get("label") or run.get("template_id") or ""
        accel = (run.get("params") or {}).get("accel")
        accel = accel if isinstance(accel, dict) else {}
        run["accelerated"] = bool(accel.get("accelerated"))
        run["accel_label"] = str(accel.get("label") or "")
        marks = {m.get("lora_key"): m for m in detail.get("marks") or []}
        for job in detail.get("jobs") or []:
            if job.get("status") == "done" and job.get("filename"):
                query = urllib.parse.urlencode({"run": run_id, "file": job["filename"]})
                job["image_url"] = "/cft/testrun/image?" + query
                job["thumb_url"] = "/cft/testrun/thumb?" + query
            job["mark"] = (marks.get(job.get("lora_key")) or {}).get("mark") or ""
        detail["marks_map"] = marks
        return detail

    def run_action(self, run_id, action):
        detail = self.store().run_action(run_id, action)
        if not detail:
            return None
        return self.run_detail(run_id)

    def set_mark(self, run_id, key, mark, note=""):
        return self.store().set_mark(run_id, key, mark, note, _now(), self.node_id())

    # ---- LoRA 测试档案（触发词 / 提示词规范 / 强度） ----

    def _entry_for(self, name):
        try:
            from . import scanner
            return scanner.entry_for(name) or {}
        except Exception:
            return {}

    def _entry_sig(self, name):
        try:
            from . import scanner
            return scanner.entry_sig(name)
        except Exception:
            return None

    def _template_for_entry(self, entry):
        return testrun_templates.match_family((entry or {}).get("base") or "")

    def _stored_profiles(self):
        try:
            return {row["lora_key"]: row for row in self.store().list_profiles()}
        except Exception:
            return {}

    def _shared_auto(self):
        try:
            return {row["lora_key"]: row for row in self.store().list_auto_profiles()}
        except Exception:
            return {}

    def _auto_for(self, name, entry, template_id, entries, sig):
        """取自动档案：命中签名缓存直接返回，否则提取并写入缓存（返回 (auto, dirty, at)）。"""
        key = lora_key(name)
        cached = entries.get(key) or {}
        if sig and cached.get("sig_key") == sig and isinstance(cached.get("auto"), dict):
            entry_at = float(cached.get("updated_at") or 0)
            if entry_at <= 0:
                entry_at = _now()
                cached["updated_at"] = entry_at
                entries[key] = cached
                return cached["auto"], True, entry_at
            return cached["auto"], False, entry_at
        auto = _profiles.extract_auto(entry, template_id)
        if not sig:
            return auto, False, 0.0
        entry_at = _now()
        entries[key] = {"sig_key": sig, "auto": auto, "updated_at": entry_at}
        return auto, True, entry_at

    def _resolve_auto(self, name, entry, template_id, entries, shared):
        """本地自动层 + 中转共享自动层合并；返回 (auto, dirty, publish)。"""
        key = lora_key(name)
        shared_row = shared.get(key) or {}
        shared_auto = shared_row.get("auto") if isinstance(shared_row.get("auto"), dict) else None
        if entry:
            sig = self._entry_sig(name)
            local_auto, dirty, entry_at = self._auto_for(name, entry, template_id, entries, sig)
            if _auto_has_info(local_auto):
                auto = local_auto
            elif shared_auto and _auto_has_info(shared_auto):
                auto = shared_auto
            else:
                auto = local_auto
            if not sig:
                return auto, dirty, None
            stale = (not shared_row
                     or int(shared_row.get("cache_v") or 0) != _profiles.CACHE_VERSION
                     or float(shared_row.get("updated_at") or 0) < entry_at)
            if stale and (_auto_has_info(local_auto)
                          or not (shared_auto and _auto_has_info(shared_auto))):
                return auto, dirty, (key, name, local_auto, sig, entry_at)
            return auto, dirty, None
        if shared_auto and shared_auto:
            return shared_auto, False, None
        return _profiles.extract_auto(entry, template_id), False, None

    def _publish_auto(self, publish):
        if not publish:
            return
        key, name, auto, sig, entry_at = publish
        try:
            self.store().set_auto_profile(key, name, auto, sig, _profiles.CACHE_VERSION,
                                          entry_at, self.node_id())
        except Exception:
            pass

    def profiles_for(self, loras):
        """返回 {lora_key: 有效档案}（本地自动层 + 中转共享自动层 + 手动覆盖）。"""
        stored = self._stored_profiles()
        shared = self._shared_auto()
        out = {}
        dirty = False
        publish = []
        with _PROFILE_CACHE_LOCK:
            entries = _ensure_profile_cache()
            for name in loras or []:
                name = str(name or "").strip()
                if not name:
                    continue
                key = lora_key(name)
                entry = self._entry_for(name)
                template_id = self._template_for_entry(entry)
                auto, changed, pub = self._resolve_auto(name, entry, template_id, entries, shared)
                dirty = dirty or changed
                if pub:
                    publish.append(pub)
                row = stored.get(key) or {}
                out[key] = _profiles.resolve(entry, row.get("profile") or {},
                                             template_id, auto=auto)
            if dirty:
                _prune_profile_cache(entries)
                _save_profile_cache(entries)
        for pub in publish:
            self._publish_auto(pub)
        return out

    def set_profile(self, lora_name, profile):
        name = str(lora_name or "").strip()
        if not name:
            raise ValueError("lora_name 不能为空")
        key = lora_key(name)
        data = _profiles.normalize_override(profile)
        self.store().set_profile(key, name, data, _now(), self.node_id())
        entry = self._entry_for(name)
        template_id = self._template_for_entry(entry)
        shared = self._shared_auto()
        with _PROFILE_CACHE_LOCK:
            entries = _ensure_profile_cache()
            auto, dirty, pub = self._resolve_auto(name, entry, template_id, entries, shared)
            if dirty:
                _prune_profile_cache(entries)
                _save_profile_cache(entries)
        self._publish_auto(pub)
        return _profiles.resolve(entry, data, template_id, auto=auto)

    def reset_profile(self, lora_name):
        return self.set_profile(lora_name, {})

    def local_results_dir(self):
        return os.path.join(_store._default_output_dir(), "cft_test")

    def image_bytes(self, run_id, filename):
        local = os.path.join(self.local_results_dir(), _safe_name(run_id), _safe_name(filename))
        if os.path.isfile(local):
            with open(local, "rb") as fh:
                return fh.read()
        store = self.store()
        if isinstance(store, RelayClient):
            data = store.fetch_result(run_id, filename)
            os.makedirs(os.path.dirname(local), exist_ok=True)
            tmp = local + ".%d.part" % os.getpid()
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, local)
            return data
        raise FileNotFoundError("图片不存在：%s" % filename)

    def sync_run(self, run_id):
        """把中转上的结果图拉到本地 output/cft_test/<run_id>/（本地模式直接返回）。"""
        detail = self.run_detail(run_id)
        if not detail:
            return 0
        store = self.store()
        fetched = 0
        if isinstance(store, RelayClient):
            for job in detail.get("jobs") or []:
                if job.get("status") != "done" or not job.get("filename"):
                    continue
                local = os.path.join(self.local_results_dir(), _safe_name(run_id),
                                     _safe_name(job["filename"]))
                if os.path.isfile(local):
                    continue
                data = store.fetch_result(run_id, job["filename"])
                os.makedirs(os.path.dirname(local), exist_ok=True)
                tmp = local + ".%d.part" % os.getpid()
                with open(tmp, "wb") as fh:
                    fh.write(data)
                os.replace(tmp, local)
                fetched += 1
        return fetched

    def export_gallery(self, run_id):
        detail = self.run_detail(run_id)
        if not detail:
            raise ValueError("run 不存在")
        self.sync_run(run_id)
        target_dir = os.path.join(self.local_results_dir(), _safe_name(run_id))
        os.makedirs(target_dir, exist_ok=True)
        target = os.path.join(target_dir, "gallery.html")
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(gallery_html(detail))
        return {"path": target, "url": "/cft/testrun/gallery?run=" + urllib.parse.quote(run_id)}

    def gallery_path(self, run_id):
        return os.path.join(self.local_results_dir(), _safe_name(run_id), "gallery.html")

    def templates(self):
        caps = self.capabilities()
        available = caps.get("available") or {}
        out = testrun_templates.public_templates(available)
        for item in out:
            tpl = testrun_templates.get(item["id"])
            item["models"] = list(available.get("ckpt" if tpl["loader"] == "checkpoint"
                                                else "unet") or [])
            item["clips"] = list(available.get("clip") or []) if tpl["loader"] != "checkpoint" else []
            item["vaes"] = list(available.get("vae") or []) if tpl["loader"] != "checkpoint" else []
        return out

    def state(self):
        st = self.settings()
        store = self.store()
        relay_ok = None
        if st["testrun_relay_url"]:
            try:
                store.ping()
                relay_ok = True
            except Exception:
                relay_ok = False
        nodes = []
        try:
            nodes = store.list_nodes()
        except Exception:
            pass
        caps = self.capabilities()
        return {
            "ok": True,
            "mode": "relay" if st["testrun_relay_url"] else "local",
            "relay_url": st["testrun_relay_url"],
            "relay_ok": relay_ok,
            "has_token": bool(st["testrun_relay_token"]),
            "node": {"id": self.node_id(), "name": self.node_name(), "url": self.node_url(),
                     "gpu": caps.get("gpu") or "", "vram_gb": caps.get("vram_gb") or 0,
                     "comfyui": caps.get("comfyui") or ""},
            "nodes": nodes,
            "capabilities": {"families": caps.get("families") or [],
                             "available": caps.get("available") or {},
                             "gpu": caps.get("gpu") or "", "vram_gb": caps.get("vram_gb") or 0,
                             "comfyui": caps.get("comfyui") or ""},
            "settings": {k: st[k] for k in (
                "testrun_relay_url", "testrun_node_name", "testrun_node_url",
                "testrun_worker_enabled", "testrun_yield_to_manual", "testrun_lora_cache_gb")},
        }


_MANAGER = None
_MANAGER_LOCK = threading.Lock()


def manager():
    global _MANAGER
    with _MANAGER_LOCK:
        if _MANAGER is None:
            _MANAGER = Manager()
        return _MANAGER
