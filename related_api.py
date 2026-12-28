# -*- coding: utf-8 -*-
"""关联发现 / 模型目录的 RPC 方法（Api 的 mixin）。

从 webui.py 拆出：发现（同步 + 异步进度/取消）、分组计划、逐项版本切换、入队（体积上限/确认/仅入队不开始）、
目录检索分页/决策/清理/关注同步/替代、策略设置（通配/覆盖/导入导出/恢复默认）。
"""
import json
import os
import threading
import time
import uuid
from functools import wraps

import asset_state
import civitai_api
import config
import model_catalog
import model_integrity
import related_models
import tab_pending

API_KEY_REQUIRED_MSG = "请先在设置 → 目录与账号填写并保存 Civitai API Key"
_DISCOVER_JOB_TTL = 3600
_DISCOVER_JOB_KEEP = 20


def requires_civitai_key(kind="dict"):
    """Block new online work without changing local models, histories or running tasks."""
    def decorate(fn):
        @wraps(fn)
        def guarded(self, *args, **kwargs):
            if not str((getattr(self, "cfg", None) or {}).get("api_key") or "").strip():
                if kind == "bool":
                    return False
                result = {"ok": False, "started": False, "requires_api_key": True,
                          "msg": API_KEY_REQUIRED_MSG}
                return json.dumps(result, ensure_ascii=False) if kind == "json" else result
            return fn(self, *args, **kwargs)
        return guarded
    return decorate


class _DiscoverCancelled(Exception):
    pass


def _note(code, params=None, text=""):
    return {"code": code, "params": params or {}, "text": text or code}


def _fail(code, params=None, text=""):
    return {"ok": False, "msg": text or code, "msg_code": code, "msg_params": params or {}}


class RelatedApiMixin:
    # ---------------- 基础 ----------------

    def _catalog(self):
        path = os.path.join(config.APP_DIR, "catalog.sqlite3")
        cat = getattr(self, "_model_catalog", None)
        if cat is None or getattr(cat, "path", "") != path:
            cat = model_catalog.Catalog(path)
            self._model_catalog = cat
        return cat

    def _local_model_index(self):
        """本地模型索引：{model_id: [{version_id, path, base, name, file_name, size_kb, sha256}]}。"""
        rows = getattr(self, "model_rows", None) or []
        if not rows:
            rows = (getattr(self, "mm_scan_state", None) or {}).get("rows") or []
        index = {}
        for row in rows:
            mid = str(row.get("modelId") or "").strip()
            if not mid:
                continue
            sha = str(row.get("hash") or "").strip().lower()
            index.setdefault(mid, []).append({
                "version_id": str(row.get("verId") or "").strip(),
                "path": row.get("path") or "",
                "base": row.get("base") or "",
                "name": row.get("civitai_name") or row.get("name") or "",
                "file_name": row.get("name") or "",
                "size_kb": round(float(row.get("size") or 0) / 1024.0, 2),
                "sha256": sha if len(sha) == 64 else "",
            })
        return index

    def _hash_index(self):
        """内容哈希索引 → {sha256: path}（按文件 mtime 缓存）。"""
        path = self._hash_index_path()
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return {}
        cached = getattr(self, "_related_hash_cache", None)
        if cached and cached[0] == mtime:
            return cached[1]
        try:
            data, _warnings = model_integrity.load_index(path)
            index = related_models.build_hash_index(data.get("entries") or {})
        except Exception:
            index = {}
        self._related_hash_cache = (mtime, index)
        return index

    def _related_fetch_model(self, model_id, max_age=120):
        """短时缓存模型详情：批量评估/入队同一模型时只请求一次接口。"""
        key = str(model_id or "").strip()
        if not key:
            return None
        cache = getattr(self, "_related_model_cache", None)
        if cache is None:
            cache = self._related_model_cache = {}
        now = time.time()
        hit = cache.get(key)
        if hit and now - hit[0] < max_age:
            return hit[1]
        model = related_models.normalize_model(self.api.get_model(key))
        if model:
            cache[key] = (now, model)
            if len(cache) > 2000:
                for old_key in sorted(cache, key=lambda k: cache[k][0])[:500]:
                    cache.pop(old_key, None)
        return model

    def _related_policy(self):
        return related_models.normalize_policy(self.cfg.get("base_model_policy"))

    def _related_plan_defaults(self):
        return related_models.normalize_plan_defaults(self.cfg.get("related_plan_defaults"))

    def _related_options(self):
        try:
            max_gb = float(self.cfg.get("max_plan_gb") or 0)
        except (TypeError, ValueError):
            max_gb = 0.0
        return {
            "max_plan_gb": max(0.0, max_gb),
            "catalog_enabled": bool(self.cfg.get("catalog_enabled", True)),
            "workflow_download_enabled": bool(self.cfg.get("workflow_download_enabled", True)),
            "catalog_auto_sync": bool(self.cfg.get("catalog_auto_sync", False)),
            "tab_new_auto_download": self.cfg.get("tab_new_auto_download") is True,
            "tab_new_auto_download_require_base": self.cfg.get("tab_new_auto_download_require_base", True) is not False,
            "tab_new_auto_download_followed_only": self.cfg.get("tab_new_auto_download_followed_only") is True,
            "tab_new_auto_download_min_dwell_s": max(0, int(self.cfg.get("tab_new_auto_download_min_dwell_s") or 0)),
            "tab_new_auto_close_downloaded": self.cfg.get("tab_new_auto_close_downloaded") is True,
        }

    def _workflow_dest_dir(self):
        base = (self._download_target_state()[0] or self.cfg.get("download_dir") or "").strip()
        return os.path.join(base, "Workflows") if base else ""

    def _related_author_models(self, username, max_pages=5, state=None):
        """作者模型列表（游标分页，内存 + 目录缓存 24h）；单页失败返回已取到的部分。"""
        username = str(username or "").strip()
        self._related_author_failed = False
        if state is not None:
            state["author_failed"] = False
        if not username:
            return []
        cache = getattr(self, "_related_author_cache", None)
        if cache is None:
            cache = self._related_author_cache = {}
        now = time.time()
        hit = cache.get(username)
        if hit and now - hit[0] < 86400:
            return hit[1]
        try:
            stored = self._catalog().author_cache_get(username, 86400)
        except Exception:
            stored = None
        if stored:
            cache[username] = (now, stored)
            return stored
        models, cursor, pages, failed = [], None, 0, False
        while pages < max_pages:
            params = {"username": username, "limit": 100}
            if cursor:
                params["cursor"] = cursor
            try:
                data = self.api.list_models(params)
            except Exception:
                failed = True
                break
            items = data.get("items") if isinstance(data, dict) else None
            if not isinstance(items, list):
                failed = True
                break
            for item in items:
                model = related_models.normalize_model(item)
                if model:
                    models.append(model)
            meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
            cursor = meta.get("nextCursor")
            pages += 1
            if not cursor:
                break
            time.sleep(0.25)
        if failed:
            self._related_author_failed = True
            if state is not None:
                state["author_failed"] = True
        elif models:
            cache[username] = (now, models)
            try:
                self._catalog().author_cache_put(username, models, complete=True)
            except Exception:
                pass
        return models

    def _collection_expected(self, collection, expected=0):
        count = int(expected or 0)
        if not count and isinstance(collection, dict):
            count = int(collection.get("itemCount") or collection.get("item_count") or 0)
        return max(0, count)

    def _collection_api_items(self, cid, max_pages):
        models, seen, cursor, pages = [], set(), None, 0
        while pages < max_pages:
            params = {"collectionId": cid, "limit": 100}
            if cursor:
                params["cursor"] = cursor
            data = self.api.list_models(params)
            items = data.get("items") if isinstance(data, dict) else None
            if not isinstance(items, list) or not items:
                break
            added = 0
            for item in items:
                if not isinstance(item, dict):
                    continue
                model = related_models.normalize_model(item)
                if model and str(model["id"]) not in seen:
                    seen.add(str(model["id"]))
                    models.append(model)
                    added += 1
            meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
            cursor = meta.get("nextCursor")
            pages += 1
            if not cursor or not added:
                break
            time.sleep(0.2)
        return models

    def _collection_trpc_items(self, cid, owner, max_pages):
        models, seen, cursor, pages = [], set(), None, 0
        known = {str(m.get("id")): m for m in self._related_author_models(owner)} if owner else {}
        while pages < max_pages:
            payload = {"periodMode": "published", "collectionId": int(cid), "sort": "Newest",
                       "pending": False, "browsingLevel": 1, "direction": "forward",
                       "limit": 100}
            if cursor:
                payload["cursor"] = cursor
            res = self.api.trpc_query("model.getAll", payload)
            data = res.get("data") if isinstance(res, dict) else None
            if res.get("status") != "ok" or not isinstance(data, dict):
                break
            items = data.get("items") or data.get("models") or []
            if not isinstance(items, list) or not items:
                break
            added = 0
            for item in items:
                if not isinstance(item, dict):
                    continue
                if item.get("modelVersions"):
                    model = related_models.normalize_model(item)
                elif str(item.get("id") or "") in known:
                    model = known[str(item.get("id"))]
                elif item.get("id"):
                    try:
                        model = related_models.normalize_model(self.api.get_model(item["id"]))
                    except Exception:
                        model = None
                else:
                    model = None
                if model and str(model["id"]) not in seen:
                    seen.add(str(model["id"]))
                    models.append(model)
                    added += 1
            meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
            cursor = data.get("nextCursor") or meta.get("nextCursor")
            pages += 1
            if not cursor or not added:
                break
            time.sleep(0.2)
        return models

    def _related_collection_items(self, collection_id, collection=None, seed_model=None,
                                  expected=0, max_pages=10):
        """合集条目：公开 API（分页）→ tRPC（带 Key，分页）→ 同作者 + 标签/前缀启发式回退。

        返回 (models, source, note|None, expected)。
        """
        cid = str(collection_id or "").strip()
        if not cid.isdigit():
            return [], "none", _note("related.msg.invalidCollectionId", {}, "合集 ID 无效"), 0
        expected = self._collection_expected(collection, expected)
        owner = ""
        if isinstance(collection, dict):
            user = collection.get("user")
            owner = str((user or {}).get("username") or "") if isinstance(user, dict) else str(user or "")
        if not owner and seed_model:
            creator = seed_model.get("creator")
            owner = str((creator or {}).get("username") or "") if isinstance(creator, dict) else str(creator or "")
        try:
            models = self._collection_api_items(cid, max_pages)
            if models:
                return models, "api", None, expected
        except Exception:
            pass
        try:
            models = self._collection_trpc_items(cid, owner, max_pages)
            if models:
                return models, "trpc", None, expected
        except Exception:
            pass
        if owner:
            author_models = self._related_author_models(owner)
            name = str((collection or {}).get("name") or "")
            count = expected or int((collection or {}).get("itemCount") or
                                    (collection or {}).get("item_count") or 0)
            picked, confidence = related_models.collection_fallback_models(
                author_models, name, seed_model, count)
            if picked:
                note = _note(
                    "related.note.collectionFallback",
                    {"count": len(picked), "confidence": confidence},
                    "合集条目接口不可用，按同作者 + 标签/前缀匹配（%d 项，置信度 %s）" % (
                        len(picked), confidence))
                return picked, "author_fallback", note, expected
        return [], "none", _note("related.note.collectionUnavailable", {},
                                 "合集条目暂不可用（Civitai 接口限制）"), expected

    def _collection_diff_note(self, expected, count):
        if expected and count < expected:
            return _note(
                "related.note.collectionDiff",
                {"expected": expected, "count": count, "missing": expected - count},
                "合集页面显示 %d 项，实际获取 %d 项（差 %d 项，可能为未发布/受限条目）" % (
                    expected, count, expected - count))
        return None

    # ---------------- 发现（同步 + 异步） ----------------

    def _new_discover_job(self):
        jobs = getattr(self, "_discover_jobs", None)
        if jobs is None:
            jobs = self._discover_jobs = {}
            self._discover_jobs_lock = threading.Lock()
        now = time.time()
        with self._discover_jobs_lock:
            for key in [k for k, v in jobs.items()
                        if v.get("status") != "running" and
                        now - float(v.get("finished_at") or v.get("started_at") or 0) > _DISCOVER_JOB_TTL]:
                jobs.pop(key, None)
            while len(jobs) >= _DISCOVER_JOB_KEEP:
                oldest = min(jobs.items(), key=lambda kv: kv[1].get("started_at") or 0)
                if oldest[1].get("status") == "running":
                    break
                jobs.pop(oldest[0], None)
        return {
            "id": uuid.uuid4().hex[:12], "status": "running",
            "progress": {"stage": "seed", "current": 0, "total": 0, "at": now},
            "result": None, "error": "", "error_code": "", "error_params": {},
            "started_at": now, "finished_at": 0, "cancel": threading.Event(),
        }

    def _related_discover_run(self, url, version_overrides=None, job=None):
        job = job if isinstance(job, dict) else self._new_discover_job()
        progress, cancel = job["progress"], job["cancel"]

        def step(stage, current=0, total=0):
            if cancel.is_set():
                raise _DiscoverCancelled()
            progress.update({"stage": stage, "current": current, "total": total,
                             "at": time.time()})

        seed = related_models.parse_seed(url)
        if seed["kind"] == "download":
            step("seed")
            try:
                model_id, _version_id = self.api.resolve_url(url)
            except Exception as e:
                return _fail("related.msg.downloadResolveFailed", {"msg": str(e)[:120]},
                             "下载链接解析失败：%s" % str(e)[:120])
            if model_id:
                seed = {"kind": "model", "id": str(model_id), "url": url}
        if seed["kind"] == "unknown":
            return _fail("related.msg.unknownSeed", {}, "无法解析链接：支持模型 / 合集 / 作者页链接")
        site_base = self._site_base()
        policy = self._related_policy()
        plan_defaults = self._related_plan_defaults()
        options = self._related_options()
        workflow_enabled = options["workflow_download_enabled"]
        local_index = self._local_model_index()
        hash_index = self._hash_index()
        catalog = self._catalog()
        overrides = version_overrides if isinstance(version_overrides, dict) else {}
        out = {"ok": True, "seed": seed, "model": None, "collections": [],
               "author": None, "recommended": [], "policy": policy,
               "plan_defaults": plan_defaults, "options": options, "notes": []}
        if seed["kind"] == "model":
            step("model")
            try:
                model = related_models.normalize_model(self.api.get_model(seed["id"]))
            except Exception as e:
                return _fail("related.msg.modelNotFound", {"msg": str(e)[:120]},
                             "模型不存在或无法读取：%s" % str(e)[:120])
            if not model:
                return _fail("related.msg.modelNotFound", {}, "模型不存在或无法读取")
            seed["model_id"] = str(model["id"])
            step("page")
            html = self.api.get_model_page_html(seed["id"])
            page = related_models.parse_model_page(html) if html else {
                "collections": [], "recommended": []}
            out["collections"] = page["collections"]
            step("recommended", 0, len(page["recommended"]))
            rec_models = {}
            for index, rec in enumerate(page["recommended"]):
                step("recommended", index, len(page["recommended"]))
                try:
                    rec_model = related_models.normalize_model(self.api.get_model(rec["model_id"]))
                except Exception:
                    rec_model = None
                if rec_model:
                    rec_models[str(rec["model_id"])] = rec_model
            out["recommended"] = related_models.recommended_plan_items(
                page["recommended"], plan_defaults, site_base, policy=policy,
                local_index=local_index, hash_index=hash_index, models=rec_models,
                workflow_enabled=workflow_enabled)
            step("plan")
            out["model"] = related_models.evaluate_model(
                model, policy, local_index, site_base=site_base,
                version_id=str(overrides.get(str(model["id"])) or ""),
                hash_index=hash_index, workflow_enabled=workflow_enabled)
            catalog.upsert_model(model, source={"kind": "seed", "ref": str(model["id"]),
                                                "name": model["name"], "reason": "seed"},
                                 recommended=page["recommended"], site_base=site_base)
            catalog.record_evaluation([out["model"]])
            creator = (model.get("creator") or {}).get("username") or ""
            if creator:
                step("author")
                state = {}
                author_models = self._related_author_models(creator, state=state)
                out["author"] = {"username": creator, "total": len(author_models),
                                 "groups": related_models.group_author_series(author_models, model)}
                if state.get("author_failed"):
                    out["notes"].append(_note(
                        "related.note.authorFailed", {},
                        "作者作品列表读取失败（网络或接口限流），作者系列可能不完整"))
            for rec in page["recommended"]:
                rec_model = rec_models.get(str(rec.get("model_id") or ""))
                if rec_model:
                    catalog.upsert_model(rec_model, source={
                        "kind": "recommended", "ref": str(model["id"]), "name": model["name"],
                        "reason": "required" if rec.get("is_required") else "recommended"},
                        site_base=site_base)
        elif seed["kind"] == "collection":
            step("collection")
            try:
                collection = self.api.get_collection(seed["id"])
            except Exception as e:
                return _fail("related.msg.collectionNotFound", {"msg": str(e)[:120]},
                             "合集不存在或无法读取：%s" % str(e)[:120])
            out["collection"] = collection
            items, source, note, expected = self._related_collection_items(
                seed["id"], collection)
            if note:
                out["notes"].append(note)
            diff = self._collection_diff_note(expected, len(items))
            if diff:
                out["notes"].append(diff)
            out["collection_items"] = {"source": source, "count": len(items),
                                       "expected": expected,
                                       "missing": max(0, expected - len(items))}
            step("plan")
            plan = related_models.build_plan(
                items, policy, local_index, kind="collection", site_base=site_base,
                hash_index=hash_index, workflow_enabled=workflow_enabled,
                version_overrides=overrides)
            out["plan"] = plan
            catalog.record_evaluation(plan["items"])
            catalog.upsert_models(items, source={
                "kind": "collection", "ref": str(seed["id"]),
                "name": collection.get("name") or "", "reason": "collection",
                "confidence": "exact" if source in ("api", "trpc") else "heuristic"},
                site_base=site_base)
        elif seed["kind"] == "author":
            step("author")
            username = seed["id"]
            state = {}
            author_models = self._related_author_models(username, state=state)
            out["author"] = {"username": username, "total": len(author_models),
                             "groups": related_models.group_author_series(author_models)}
            if state.get("author_failed"):
                out["notes"].append(_note(
                    "related.note.authorFailed", {},
                    "作者作品列表读取失败（网络或接口限流），作者系列可能不完整"))
        elif seed["kind"] == "image":
            step("image")
            try:
                parsed = json.loads(self.parse_image_models(url))
            except Exception:
                parsed = {"ok": False, "msg": "图片页解析失败"}
            if not parsed.get("ok"):
                return _fail("related.msg.imageParseFailed",
                             {"msg": parsed.get("msg") or ""},
                             parsed.get("msg") or "图片页解析失败")
            models = []
            for res in parsed.get("resources") or []:
                mid = res.get("modelId")
                if not mid:
                    continue
                try:
                    model = related_models.normalize_model(self.api.get_model(mid))
                except Exception:
                    model = None
                if model:
                    models.append(model)
            step("plan")
            plan = related_models.build_plan(
                models, policy, local_index, kind="image", site_base=site_base,
                hash_index=hash_index, workflow_enabled=workflow_enabled,
                version_overrides=overrides)
            out["plan"] = plan
            catalog.record_evaluation(plan["items"])
            catalog.upsert_models(models, source={"kind": "image", "ref": seed["id"],
                                                  "name": "image", "reason": "image"},
                                  site_base=site_base)
        out["follows"] = catalog.follows()
        step("done")
        return out

    @requires_civitai_key("dict")
    def related_discover(self, url, version_overrides=None):
        """解析种子链接并发现关联（同步）：作者系列 / 合集 / 推荐资源。"""
        job = self._new_discover_job()
        try:
            result = self._related_discover_run(url, version_overrides, job)
        except _DiscoverCancelled:
            return _fail("related.msg.cancelled", {}, "已取消")
        job["result"] = result
        job["status"] = "done"
        job["finished_at"] = time.time()
        return result

    @requires_civitai_key("dict")
    def related_discover_start(self, url, version_overrides=None):
        """启动异步发现任务，返回 job_id；前端轮询 related_discover_state 获取进度。"""
        url = str(url or "").strip()
        if not url:
            return _fail("related.emptySeed", {}, "请先粘贴模型、合集或作者页链接")
        job = self._new_discover_job()
        jobs = getattr(self, "_discover_jobs", None)
        if jobs is None:
            jobs = self._discover_jobs = {}
            self._discover_jobs_lock = threading.Lock()
        with self._discover_jobs_lock:
            jobs[job["id"]] = job

        def run():
            try:
                result = self._related_discover_run(url, version_overrides, job)
                job["result"] = result
                job["status"] = "done"
            except _DiscoverCancelled:
                job["status"] = "cancelled"
            except Exception as e:
                job["status"] = "error"
                job["error"] = str(e)[:300]
                job["error_code"] = "related.msg.discoverFailed"
                job["error_params"] = {"msg": str(e)[:160]}
            finally:
                job["finished_at"] = time.time()

        threading.Thread(target=run, daemon=True, name="cft-related-discover").start()
        return {"ok": True, "job_id": job["id"], "status": "running"}

    def related_discover_state(self, job_id):
        jobs = getattr(self, "_discover_jobs", None) or {}
        job = jobs.get(str(job_id or ""))
        if not job:
            return {"ok": False, "status": "missing", "msg": "任务不存在",
                    "msg_code": "related.msg.jobMissing", "msg_params": {}}
        return {"ok": True, "job_id": job["id"], "status": job["status"],
                "progress": dict(job["progress"]), "result": job["result"],
                "error": job.get("error") or "", "error_code": job.get("error_code") or "",
                "error_params": job.get("error_params") or {}}

    def related_discover_cancel(self, job_id):
        jobs = getattr(self, "_discover_jobs", None) or {}
        job = jobs.get(str(job_id or ""))
        if not job:
            return {"ok": False, "status": "missing", "msg": "任务不存在",
                    "msg_code": "related.msg.jobMissing", "msg_params": {}}
        if job["status"] == "running":
            job["cancel"].set()
        return {"ok": True, "job_id": job["id"], "status": job["status"]}

    # ---------------- 分组计划 / 逐项版本切换 ----------------

    @requires_civitai_key("dict")
    def related_group(self, kind, ref="", seed_model_id="", version_overrides=None):
        """按分组取下载计划：合集 / 作者前缀 / 作者标签 / 作者全部。"""
        kind = str(kind or "").strip()
        ref = str(ref or "").strip()
        site_base = self._site_base()
        policy = self._related_policy()
        options = self._related_options()
        local_index = self._local_model_index()
        hash_index = self._hash_index()
        catalog = self._catalog()
        notes, confidence, source_name, models, expected = [], "exact", "", [], 0
        if kind == "collection":
            collection = None
            try:
                collection = self.api.get_collection(ref)
            except Exception:
                pass
            models, source, note, expected = self._related_collection_items(ref, collection)
            if note:
                notes.append(note)
            diff = self._collection_diff_note(expected, len(models))
            if diff:
                notes.append(diff)
            source_name = (collection or {}).get("name") or ""
            confidence = "exact" if source in ("api", "trpc") else "heuristic"
        elif kind in ("prefix", "tag", "author"):
            username, _, value = ref.partition("|")
            state = {}
            author_models = self._related_author_models(username, state=state)
            if state.get("author_failed") and not author_models:
                return _fail("related.msg.authorFailed", {},
                             "作者作品列表读取失败（网络或接口限流），请稍后重试")
            models = related_models.filter_group(author_models, {"kind": kind, "name": value})
            source_name = username
            ref = username
        else:
            return _fail("related.msg.unsupportedKind", {}, "不支持的关联类型")
        plan = related_models.build_plan(
            models, policy, local_index, kind=kind, site_base=site_base,
            hash_index=hash_index, workflow_enabled=options["workflow_download_enabled"],
            version_overrides=version_overrides)
        catalog.record_evaluation(plan["items"])
        catalog.upsert_models(models, source={"kind": kind, "ref": ref, "name": source_name,
                                              "reason": kind, "confidence": confidence},
                              site_base=site_base)
        return {"ok": True, "kind": kind, "ref": ref, "source_name": source_name,
                "confidence": confidence, "plan": plan, "note": notes[0]["text"] if notes else "",
                "notes": notes, "follows": catalog.follows(),
                "collection_items": {"count": len(models), "expected": expected,
                                     "missing": max(0, expected - len(models))}
                if kind == "collection" else None}

    def related_evaluate(self, model_id, version_id="", kind="model"):
        """按指定版本重新评估单个模型（计划里逐项切换版本用，不联网优先读目录）。"""
        mid = str(model_id or "").strip()
        if not mid:
            return _fail("catalog.msg.missingModelId", {}, "缺少模型 ID")
        catalog = self._catalog()
        model = catalog.get_model(mid)
        if not model:
            try:
                model = self._related_fetch_model(mid)
            except Exception:
                model = None
        if not model:
            return _fail("related.msg.modelNotFound", {}, "模型不存在或无法读取")
        options = self._related_options()
        item = related_models.evaluate_model(
            model, self._related_policy(), self._local_model_index(),
            kind=str(kind or "model"), site_base=self._site_base(),
            version_id=str(version_id or ""), hash_index=self._hash_index(),
            workflow_enabled=options["workflow_download_enabled"])
        return {"ok": True, "item": item}

    # ---------------- 入队 ----------------

    def _resolve_enqueue_item(self, item):
        model_id = str(item.get("model_id") or "").strip()
        version_id = str(item.get("version_id") or "").strip()
        file_id = str(item.get("file_id") or "").strip()
        if not model_id or not version_id:
            raise civitai_api.CivitaiError("缺少模型或版本 ID")
        model = self._related_fetch_model(model_id)
        if not model:
            raise civitai_api.CivitaiError("模型不存在")
        version = next((v for v in model.get("modelVersions") or []
                        if str(v.get("id")) == version_id), None)
        if version is None:
            version = self.api.get_model_version(version_id)
        if file_id:
            file = next((f for f in version.get("files") or []
                         if str(f.get("id")) == file_id), None)
            if file is None:
                raise civitai_api.CivitaiError("指定文件不属于这个版本")
        else:
            file = related_models.primary_file(version, model.get("type"))
        if file is None:
            raise civitai_api.CivitaiError("该版本没有可下载文件")
        size_kb = float(item.get("size_kb") or 0) or float(file.get("sizeKB") or 0)
        return model, version, file, size_kb

    @requires_civitai_key("dict")
    def related_enqueue(self, items, options=None):
        """把计划里勾选的条目加入下载队列（显式版本/文件，按 (modelId, versionId) 去重）。

        options: {max_gb, confirm, start}；超过体积上限时先返回 needs_confirm，确认后再入队；
        start=False 时只入队不开始（任务保持暂停）。
        """
        items = [i for i in (items or []) if isinstance(i, dict)]
        if not items:
            return _fail("related.msg.noItems", {}, "没有选中任何条目")
        options = options if isinstance(options, dict) else {}
        try:
            max_gb = float(options.get("max_gb") or 0)
        except (TypeError, ValueError):
            max_gb = 0.0
        confirm = bool(options.get("confirm"))
        start = options.get("start", True) is not False
        catalog = self._catalog()
        resolved, results, failed, total_kb = [], [], 0, 0.0
        for item in items[:500]:
            model_id = str(item.get("model_id") or "").strip()
            version_id = str(item.get("version_id") or "").strip()
            try:
                model, version, file, size_kb = self._resolve_enqueue_item(item)
                total_kb += size_kb
                resolved.append((item, model, version, file))
            except Exception as e:
                failed += 1
                results.append({"model_id": model_id, "version_id": version_id,
                                "ok": False, "msg": str(e)[:200]})
        if max_gb > 0 and total_kb > max_gb * 1024 * 1024 and not confirm:
            return {"ok": False, "needs_confirm": True, "total_kb": round(total_kb, 2),
                    "max_gb": max_gb, "failed": failed, "items": results,
                    "msg": "所选条目合计 %.2f GB，超过单次上限 %.2f GB，请确认后继续" % (
                        total_kb / 1024.0 / 1024.0, max_gb),
                    "msg_code": "related.msg.planTooLarge",
                    "msg_params": {"total": round(total_kb / 1024.0 / 1024.0, 2),
                                   "max": round(max_gb, 2)}}
        added, skipped = 0, 0
        for item, model, version, file in resolved:
            model_id = str(model.get("id") or "")
            version_id = str(version.get("id") or "")
            source = {"kind": str(item.get("source_kind") or item.get("kind") or ""),
                      "ref": str(item.get("source_ref") or ""),
                      "name": str(item.get("source_name") or ""),
                      "reason": str(item.get("reason") or "")}
            try:
                url = related_models.model_url(model_id, self._site_base())
                res = self._enqueue_one(url, _version=version, _file=file,
                                        _model_id=model_id, _model_obj=model, start=start)
                ok = bool(res.get("ok"))
                if ok:
                    added += 1
                    catalog.set_decision(model_id, version_id, "queued",
                                         reason=source["reason"],
                                         task_id=str(res.get("task_id") or ""))
                elif res.get("skipped"):
                    skipped += 1
                else:
                    failed += 1
                catalog.upsert_model(model, source={
                    "kind": source["kind"], "ref": source["ref"], "name": source["name"],
                    "reason": source["reason"], "version_id": version_id},
                    site_base=self._site_base())
                results.append({"model_id": model_id, "version_id": version_id, "ok": ok,
                                "skipped": bool(res.get("skipped")), "msg": res.get("msg") or "",
                                "task_id": res.get("task_id") or ""})
            except Exception as e:
                failed += 1
                results.append({"model_id": model_id, "version_id": version_id,
                                "ok": False, "msg": str(e)[:200]})
        msg = "已加入队列 %d 项" % added
        if skipped:
            msg += "，跳过 %d 项（已存在或在队列中）" % skipped
        if failed:
            msg += "，失败 %d 项" % failed
        if not start and added:
            msg += "（未开始下载，任务保持暂停）"
        return {"ok": added > 0, "added": added, "skipped": skipped, "failed": failed,
                "items": results, "total_kb": round(total_kb, 2), "started": start,
                "msg": msg, "msg_code": "related.msg.enqueueResult",
                "msg_params": {"added": added, "skipped": skipped, "failed": failed}}

    # ---------------- 模型目录 ----------------

    def _catalog_reconcile_tasks(self):
        try:
            tasks = getattr(getattr(self, "dl", None), "tasks", None) or []
            return self._catalog().reconcile_tasks(tasks)
        except Exception:
            return 0

    def _catalog_reconcile_task(self, task):
        try:
            info = getattr(task, "info", None) or {}
            if not str(info.get("model_id") or ""):
                return 0
            return self._catalog().reconcile_tasks([task])
        except Exception:
            return 0

    def catalog_search(self, query="", filters=None):
        filters = filters if isinstance(filters, dict) else {}
        catalog = self._catalog()
        self._catalog_reconcile_tasks()
        page = int(filters.get("page") or 1)
        page_size = int(filters.get("page_size") or filters.get("limit") or 50)
        result = catalog.search_page(query=query, status=filters.get("status", ""),
                                     base_model=filters.get("base_model", ""),
                                     model_type=filters.get("type", ""),
                                     source=filters.get("source", ""),
                                     page=page, page_size=page_size)
        local_index = self._local_model_index()
        for row in result["items"]:
            version = row.get("version") or {}
            vid = str(version.get("version_id") or "")
            entries = local_index.get(str(row.get("model_id") or "")) or []
            local = next((e for e in entries if str(e.get("version_id") or "") == vid), None)
            row["local"] = bool(local)
            row["local_path"] = (local or {}).get("path") or \
                (row.get("decision") or {}).get("local_path") or ""
        return {"ok": True, "items": result["items"], "total": result["total"],
                "page": result["page"], "page_size": result["page_size"],
                "pages": result["pages"], "stats": catalog.stats(),
                "follows": catalog.follows()}

    def catalog_decide(self, model_id, version_id="", status="", note=""):
        status = str(status or "").strip()
        if status not in ("wanted_later", "ignored", "new"):
            return _fail("catalog.msg.invalidStatus", {}, "无效的目录状态")
        mid = str(model_id or "").strip()
        if not mid:
            return _fail("catalog.msg.missingModelId", {}, "缺少模型 ID")
        catalog = self._catalog()
        vid = str(version_id or "").strip()
        if not vid and status != "new":
            vid = catalog.latest_version_id(mid)
        catalog.set_decision(mid, vid, status, note=str(note or "")[:500])
        return {"ok": True, "msg": "已更新目录状态", "msg_code": "catalog.msg.decided",
                "msg_params": {}, "status": status}

    def catalog_reevaluate(self):
        options = self._related_options()
        summary = self._catalog().reevaluate(
            self._related_policy(), self._local_model_index(), site_base=self._site_base(),
            hash_index=self._hash_index(),
            workflow_enabled=options["workflow_download_enabled"])
        return {"ok": True, **summary}

    def catalog_follow(self, kind, ref_id, name=""):
        kind = str(kind or "").strip()
        if kind not in ("collection", "prefix", "tag", "author"):
            return _fail("catalog.msg.unsupportedFollow", {}, "不支持的关注类型")
        if not str(ref_id or "").strip():
            return _fail("catalog.msg.missingFollow", {}, "缺少关注对象")
        catalog = self._catalog()
        catalog.follow(kind, str(ref_id), str(name or ""))
        return {"ok": True, "follows": catalog.follows()}

    def catalog_unfollow(self, kind, ref_id):
        catalog = self._catalog()
        catalog.unfollow(str(kind or ""), str(ref_id or ""))
        return {"ok": True, "follows": catalog.follows()}

    @requires_civitai_key("dict")
    def catalog_sync_follows(self):
        catalog = self._catalog()
        known = catalog.known_model_ids()
        new_items, results, synced, failed = [], [], 0, 0
        site_base = self._site_base()
        for follow in catalog.follows():
            kind, ref_id = follow.get("kind"), follow.get("ref_id")
            models, error = [], ""
            try:
                if kind == "collection":
                    collection = None
                    try:
                        collection = self.api.get_collection(ref_id)
                    except Exception:
                        pass
                    expected = self._collection_expected(collection)
                    models, _source, note, _expected = self._related_collection_items(
                        ref_id, collection, expected=expected)
                    if not models:
                        error = (note or {}).get("text") or "合集条目暂不可用"
                elif kind in ("prefix", "tag", "author"):
                    username, _, value = str(ref_id).partition("|")
                    state = {}
                    author_models = self._related_author_models(username, state=state)
                    if state.get("author_failed") and not author_models:
                        error = "作者作品列表读取失败（网络或接口限流）"
                    else:
                        models = related_models.filter_group(
                            author_models, {"kind": kind, "name": value})
                        if not models and state.get("author_failed"):
                            error = "作者作品列表读取失败（网络或接口限流）"
                else:
                    error = "不支持的关注类型"
            except Exception as e:
                error = str(e)[:200]
            if error or not models:
                failed += 1
                catalog.mark_sync_failed(kind, ref_id, error or "没有取到条目")
                results.append({"kind": kind, "ref_id": ref_id,
                                "name": follow.get("name") or "", "ok": False,
                                "error": error or "没有取到条目", "new_count": 0})
                continue
            synced += 1
            before = set(known)
            catalog.upsert_models(models, source={
                "kind": kind, "ref": ref_id, "name": follow.get("name") or "",
                "reason": "follow"}, site_base=site_base, mark_new=True)
            fresh = []
            for model in models:
                mid = str(model.get("id") or "")
                if mid and mid not in before:
                    known.add(mid)
                    fresh.append({"model_id": mid, "name": model.get("name") or "",
                                  "type": model.get("type") or "",
                                  "follow": follow.get("name") or ""})
            new_items.extend(fresh)
            catalog.mark_synced(kind, ref_id, str(models[0].get("id") or ""),
                                new_count=len(fresh))
            results.append({"kind": kind, "ref_id": ref_id,
                            "name": follow.get("name") or "", "ok": True, "error": "",
                            "new_count": len(fresh), "total": len(models)})
        msg = "已同步 %d 个关注，新增 %d 项" % (synced, len(new_items))
        if failed:
            msg += "，失败 %d 个" % failed
        return {"ok": True, "synced": synced, "failed": failed,
                "total_new": len(new_items), "new_items": new_items[:100],
                "results": results, "follows": catalog.follows(),
                "msg": msg, "msg_code": "catalog.msg.syncDone",
                "msg_params": {"synced": synced, "count": len(new_items), "failed": failed}}

    @requires_civitai_key("dict")
    def catalog_alternatives(self, model_id):
        mid = str(model_id or "").strip()
        if not mid:
            return _fail("catalog.msg.missingModelId", {}, "缺少模型 ID")
        try:
            model = related_models.normalize_model(self.api.get_model(mid))
        except Exception:
            model = None
        if not model:
            return _fail("related.msg.modelNotFound", {}, "模型不存在或无法读取")
        policy = self._related_policy()
        options = self._related_options()
        local_index = self._local_model_index()
        hash_index = self._hash_index()
        site_base = self._site_base()
        candidates, seen = [], {mid}

        def add(models, source):
            for item in models:
                item_id = str(item.get("id") or "")
                if not item_id or item_id in seen:
                    continue
                seen.add(item_id)
                candidates.append((item, source))

        creator = (model.get("creator") or {}).get("username") or ""
        if creator:
            add(self._related_author_models(creator), "author")
        latest = (model.get("modelVersions") or [{}])[0]
        base = str(latest.get("baseModel") or "")
        model_type = str(model.get("type") or "")
        if base and model_type:
            try:
                data = self.api.list_models({"types": model_type, "baseModels": base,
                                             "sort": "Most Downloaded", "period": "Month",
                                             "limit": 12})
                items = [related_models.normalize_model(m) for m in data.get("items") or []
                         if isinstance(m, dict)]
                add([m for m in items if m], "same_base")
            except Exception:
                pass
        items = []
        for candidate, source in candidates[:60]:
            item = related_models.evaluate_model(
                candidate, policy, local_index, site_base=site_base,
                hash_index=hash_index,
                workflow_enabled=options["workflow_download_enabled"])
            item["source"] = source
            items.append(item)
        return {"ok": True, "items": items,
                "model": related_models.evaluate_model(
                    model, policy, local_index, site_base=site_base,
                    hash_index=hash_index,
                    workflow_enabled=options["workflow_download_enabled"])}

    def catalog_cleanup(self, days=0, orphans=True, clear=False, model_ids=None,
                        keep_follows=True):
        catalog = self._catalog()
        deleted_models, deleted_decisions, pruned = 0, 0, 0
        if model_ids:
            deleted_models = catalog.delete_models(model_ids)
        elif clear:
            counts = catalog.clear(keep_follows=keep_follows)
            deleted_models = counts.get("models", 0)
            deleted_decisions = counts.get("decisions", 0)
        else:
            if orphans:
                deleted_decisions = catalog.cleanup_orphan_decisions()
            if days and int(days) > 0:
                pruned = catalog.prune(int(days))
        msg = "已清理：删除模型 %d 个、孤立决策 %d 条、过期条目 %d 个" % (
            deleted_models, deleted_decisions, pruned)
        return {"ok": True, "deleted_models": deleted_models,
                "deleted_decisions": deleted_decisions, "pruned": pruned,
                "stats": catalog.stats(), "msg": msg,
                "msg_code": "catalog.msg.cleanupDone",
                "msg_params": {"models": deleted_models, "decisions": deleted_decisions,
                               "pruned": pruned}}

    def catalog_mark_seen(self, model_ids=None):
        catalog = self._catalog()
        cleared = catalog.mark_seen(model_ids)
        return {"ok": True, "cleared": cleared, "stats": catalog.stats()}

    # ---------------- 策略设置 ----------------

    def related_settings(self):
        return {"ok": True, "policy": self._related_policy(),
                "plan_defaults": self._related_plan_defaults(),
                "options": self._related_options(),
                "base_models": list(getattr(self, "_related_base_models_cache", []) or [])}

    def related_base_models(self):
        cache = getattr(self, "_related_base_models_cache", None)
        if cache:
            return {"ok": True, "base_models": list(cache)}
        try:
            data = self.api.get_enums()
            values = data.get("BaseModel") if isinstance(data, dict) else None
            values = [str(v) for v in values or [] if str(v).strip()]
        except Exception as e:
            return {"ok": False, "msg": str(e)[:200], "msg_code": "related.msg.baseModelsFailed",
                    "msg_params": {"msg": str(e)[:120]}, "base_models": []}
        self._related_base_models_cache = values
        return {"ok": True, "base_models": values}

    def _apply_related_options(self, options):
        if not isinstance(options, dict):
            return
        if "max_plan_gb" in options:
            try:
                self.cfg["max_plan_gb"] = max(0.0, float(options.get("max_plan_gb") or 0))
            except (TypeError, ValueError):
                self.cfg["max_plan_gb"] = 0
        for key in ("catalog_enabled", "workflow_download_enabled", "catalog_auto_sync",
                    "tab_new_auto_download", "tab_new_auto_download_require_base",
                    "tab_new_auto_download_followed_only", "tab_new_auto_close_downloaded"):
            if key in options:
                self.cfg[key] = bool(options.get(key))
        if "tab_new_auto_download_min_dwell_s" in options:
            try:
                self.cfg["tab_new_auto_download_min_dwell_s"] = max(
                    0, min(86400, int(options.get("tab_new_auto_download_min_dwell_s") or 0)))
            except (TypeError, ValueError):
                self.cfg["tab_new_auto_download_min_dwell_s"] = 0

    def _save_related_settings(self, policy=None, plan_defaults=None, options=None):
        if policy is not None:
            self.cfg["base_model_policy"] = related_models.normalize_policy(policy)
        if plan_defaults is not None:
            self.cfg["related_plan_defaults"] = related_models.normalize_plan_defaults(plan_defaults)
        self._apply_related_options(options)
        try:
            config.save(self.cfg)
        except Exception as e:
            return _fail("related.msg.saveFailed", {"msg": str(e)[:120]},
                         "保存失败：%s" % str(e)[:120])
        return {"ok": True, "policy": self._related_policy(),
                "plan_defaults": self._related_plan_defaults(),
                "options": self._related_options()}

    def related_save_settings(self, policy=None, plan_defaults=None, options=None):
        saved = self._save_related_settings(policy, plan_defaults, options)
        if not saved.get("ok"):
            return saved
        saved.update({"msg": "已保存", "msg_code": "related.msg.saved", "msg_params": {}})
        return saved

    def related_export_settings(self):
        return {"ok": True, "version": 1, "policy": self._related_policy(),
                "plan_defaults": self._related_plan_defaults(),
                "options": self._related_options()}

    def related_import_settings(self, data):
        if isinstance(data, str):
            try:
                data = json.loads(data or "{}")
            except ValueError:
                return _fail("related.msg.importInvalid", {}, "导入内容不是有效的 JSON")
        if not isinstance(data, dict):
            return _fail("related.msg.importInvalid", {}, "导入内容不是有效的 JSON")
        if not any(key in data for key in ("policy", "plan_defaults", "options")):
            return _fail("related.msg.importInvalid", {}, "导入内容缺少策略字段")
        saved = self._save_related_settings(data.get("policy"), data.get("plan_defaults"),
                                            data.get("options"))
        if not saved.get("ok"):
            return saved
        saved.update({"msg": "已导入策略", "msg_code": "related.msg.imported", "msg_params": {}})
        return saved

    def related_reset_settings(self):
        saved = self._save_related_settings(
            related_models.normalize_policy(None),
            related_models.normalize_plan_defaults(None),
            {"max_plan_gb": 0, "catalog_enabled": True,
             "workflow_download_enabled": True, "catalog_auto_sync": False,
             "tab_new_auto_download": False, "tab_new_auto_download_require_base": True,
             "tab_new_auto_download_followed_only": False,
             "tab_new_auto_download_min_dwell_s": 0, "tab_new_auto_close_downloaded": False})
        if not saved.get("ok"):
            return saved
        saved.update({"msg": "已恢复默认策略", "msg_code": "related.msg.reset", "msg_params": {}})
        return saved

    # ---------------- 新标签页待确认 ----------------

    def _tab_pending_path(self):
        return os.path.join(config.APP_DIR, tab_pending.FILE_NAME)

    def _tab_pending_state(self):
        return tab_pending.load(self._tab_pending_path())

    def _tab_pending_save(self, data):
        tab_pending.save(self._tab_pending_path(), data)

    def _tab_pending_policy(self):
        """待确认条目评估策略：只看最新版，付费/未解锁回退倒数第二新版；不按底模/时间/下载量过滤。"""
        return related_models.normalize_policy({
            "mode": "off", "version_pick": "newest_allowed_base",
            "exclude_early_access": True, "max_age_months": 0, "min_downloads": 0})

    def _tab_pending_downloaded(self, model_id):
        try:
            assets = self.asset_status_map() or {}
        except Exception:
            assets = {}
        proof = assets.get("model:%s:*" % str(model_id))
        return bool(proof and (proof.get("downloaded") or proof.get("archived")
                               or asset_state.proof_status(proof)))

    def _tab_pending_eval(self, model_id):
        """评估单个待确认模型（新版本规则）；返回 (item, model) 或 (None, None)。"""
        catalog = self._catalog()
        model = catalog.get_model(model_id)
        if not model:
            try:
                model = self._related_fetch_model(model_id)
            except Exception:
                model = None
        if not model:
            return None, None
        options = self._related_options()
        item = related_models.evaluate_model(
            model, self._tab_pending_policy(), self._local_model_index(),
            kind="model", site_base=self._site_base(), version_id="",
            hash_index=self._hash_index(),
            workflow_enabled=options["workflow_download_enabled"])
        return item, model

    def _tab_pending_summary(self, item, model=None):
        summary = {
            "name": item.get("name") or "",
            "type": item.get("type") or "",
            "creator": item.get("creator") or "",
            "base_model": item.get("base_model") or "",
            "version_id": item.get("version_id") or "",
            "version_name": item.get("version_name") or "",
            "size_kb": item.get("size_kb") or 0.0,
            "status": item.get("status") or "",
            "reason": item.get("reason") or "",
            "downloaded": item.get("status") == "local",
            "versions_count": item.get("versions_count") or 0,
            "url": item.get("url") or "",
        }
        if summary["status"] == "skipped_paid" and isinstance(model, dict):
            versions = [v for v in model.get("modelVersions") or [] if isinstance(v, dict)]
            info = self._paid_access_info(related_models._latest_version(versions), model)
            if isinstance(info, dict):
                summary["paid_kind"] = str(info.get("kind") or "")
                summary["paid_deadline"] = int(info.get("deadline") or 0)
        return summary

    def tab_pending_list(self, refresh=False, limit=20):
        """待确认的新标签页列表；对未评估条目按新版本规则评估（每次最多 limit 个）。"""
        data = self._tab_pending_state()
        items = tab_pending.pending_items(data)
        evaluated = 0
        changed = False
        for entry in items:
            if entry.get("eval") and not refresh:
                continue
            if evaluated >= max(1, int(limit or 20)):
                break
            item, model = self._tab_pending_eval(entry["model_id"])
            evaluated += 1
            changed = True
            if item is None:
                entry["eval"] = {"name": entry.get("title") or "", "status": "not_found",
                                 "reason": "not_found", "downloaded": False}
            else:
                summary = self._tab_pending_summary(item, model)
                summary["downloaded"] = bool(summary["downloaded"]
                                             or self._tab_pending_downloaded(entry["model_id"]))
                entry["eval"] = summary
        if changed:
            self._tab_pending_save(data)
        out = []
        unevaluated = 0
        for entry in items:
            ev = entry.get("eval") or {}
            if not ev:
                unevaluated += 1
            out.append({
                "model_id": entry["model_id"],
                "title": entry.get("title") or "",
                "url": entry.get("url") or "",
                "tab_ids": list(entry.get("tab_ids") or []),
                "first_seen": entry.get("first_seen") or 0,
                "status": entry.get("status") or "pending",
                "eval": ev,
            })
        counts = {"pending": len(items)}
        for entry in (data.get("items") or {}).values():
            st = entry.get("status") or "pending"
            if st != "pending":
                counts[st] = counts.get(st, 0) + 1
        return {"ok": True, "items": out, "counts": counts,
                "evaluated": evaluated, "unevaluated": unevaluated}

    def _tab_enqueue_models(self, model_ids, source_kind="browser_tab_pending", titles=None):
        """按新版本规则评估并逐个入队；返回 {ok, items, added, skipped, failed, msg}。"""
        ids = [str(x) for x in (model_ids or []) if str(x).isdigit()]
        titles = titles if isinstance(titles, dict) else {}
        data = self._tab_pending_state()
        results = []
        added = skipped = failed = 0
        for mid in ids:
            entry = (data.get("items") or {}).get(mid)
            item, model = self._tab_pending_eval(mid)
            if item is None:
                if entry is not None:
                    tab_pending.decide(data, mid, "not_found")
                results.append({"model_id": mid, "ok": False, "msg": "模型不存在或无法读取"})
                failed += 1
                continue
            summary = self._tab_pending_summary(item, model)
            if item.get("status") == "local" or self._tab_pending_downloaded(mid):
                if entry is not None:
                    tab_pending.decide(data, mid, "queued", eval=summary, reason="local")
                results.append({"model_id": mid, "ok": True, "skipped": True, "msg": "本地已有"})
                skipped += 1
                continue
            if item.get("status") != "eligible":
                if entry is not None:
                    status = "skipped_paid" if item.get("reason") == "paid" else "skipped_noversion"
                    tab_pending.decide(data, mid, status, eval=summary)
                results.append({"model_id": mid, "ok": False,
                                "msg": item.get("reason") or "不可下载"})
                failed += 1
                continue
            payload = {
                "model_id": mid, "version_id": item.get("version_id") or "",
                "file_id": item.get("file_id") or "", "size_kb": item.get("size_kb") or 0,
                "source_kind": source_kind,
                "source_ref": str((entry.get("tab_ids") or [""])[0]) if entry else "",
                "source_name": (entry.get("title") if entry else "") or titles.get(mid)
                               or item.get("name") or "",
                "reason": source_kind,
            }
            out = self.related_enqueue([payload], {"start": True})
            res = (out.get("items") or [{}])[0]
            ok = bool(res.get("ok"))
            if ok:
                added += 1
                if entry is not None:
                    tab_pending.decide(data, mid, "queued", task_id=str(res.get("task_id") or ""),
                                       eval=summary)
            elif res.get("skipped"):
                skipped += 1
                if entry is not None:
                    tab_pending.decide(data, mid, "queued", eval=summary)
            else:
                failed += 1
            results.append({"model_id": mid, "ok": ok, "skipped": bool(res.get("skipped")),
                            "msg": res.get("msg") or out.get("msg") or "",
                            "task_id": res.get("task_id") or ""})
        self._tab_pending_save(data)
        msg = "已加入队列 %d 项" % added
        if skipped:
            msg += "，跳过 %d 项" % skipped
        if failed:
            msg += "，失败 %d 项" % failed
        return {"ok": added > 0 or skipped > 0, "items": results, "added": added,
                "skipped": skipped, "failed": failed, "msg": msg,
                "msg_code": "related.msg.enqueueResult",
                "msg_params": {"added": added, "skipped": skipped, "failed": failed}}

    @requires_civitai_key("dict")
    def tab_pending_download(self, model_ids=None):
        """把选中的待确认标签页按新版本规则入队下载。"""
        ids = [str(x) for x in (model_ids or []) if str(x).isdigit()]
        if not ids:
            return _fail("related.msg.noItems", {}, "没有选中任何条目")
        return self._tab_enqueue_models(ids, "browser_tab_pending")

    @requires_civitai_key("dict")
    def tab_collect_download(self, model_ids=None, titles=None):
        """扩展「收集模式」结束时的显式提交：按新版本规则评估并入队。"""
        ids = [str(x) for x in (model_ids or []) if str(x).isdigit()]
        if not ids:
            return _fail("related.msg.noItems", {}, "没有收集到任何模型标签页")
        out = self._tab_enqueue_models(ids, "browser_tab_collect", titles=titles)
        data = self._tab_pending_state()
        seen_list = [str(x) for x in data.get("seen") or []]
        seen = set(seen_list)
        for mid in ids:
            if mid not in seen:
                seen.add(mid)
                seen_list.append(mid)
            entry = (data.get("items") or {}).get(mid)
            if entry is not None and entry.get("status") == "pending":
                tab_pending.decide(data, mid, "queued", reason="collect")
        data["seen"] = seen_list[-tab_pending.MAX_SEEN:]
        self._tab_pending_save(data)
        return out

    def tab_pending_ignore(self, model_ids=None):
        """忽略选中的待确认条目（不再出现在待确认列表）。"""
        ids = [str(x) for x in (model_ids or []) if str(x).isdigit()]
        data = self._tab_pending_state()
        changed = 0
        for mid in ids:
            if tab_pending.decide(data, mid, "ignored") is not None:
                changed += 1
        if changed:
            self._tab_pending_save(data)
        return {"ok": True, "changed": changed, "msg": "已忽略 %d 项" % changed}

    def tab_pending_clear(self):
        """忽略全部待确认条目。"""
        data = self._tab_pending_state()
        items = tab_pending.pending_items(data)
        for entry in items:
            tab_pending.decide(data, entry["model_id"], "ignored")
        if items:
            self._tab_pending_save(data)
        return {"ok": True, "changed": len(items), "msg": "已忽略 %d 项" % len(items)}

    def _tab_pending_observe(self, rows):
        """标签页索引上报后调用：新模型进入待确认；按设置触发自动下载。"""
        data = self._tab_pending_state()
        added = tab_pending.observe(data, rows)
        self._tab_pending_save(data)
        self._tab_pending_ensure_worker()
        return added

    def _tab_pending_ensure_worker(self):
        if getattr(self, "_tab_pending_worker", None) is not None:
            return
        worker = threading.Thread(target=self._tab_pending_worker_loop, daemon=True,
                                  name="cft-tab-pending")
        self._tab_pending_worker = worker
        worker.start()

    def _tab_pending_worker_loop(self):
        while True:
            time.sleep(15)
            try:
                self._tab_pending_auto_tick()
            except Exception:
                pass

    def _tab_pending_auto_tick(self):
        """自动下载（默认关闭）：只对满足停留时长/底模白名单/关注作者/未下载的待确认条目入队。"""
        if self.cfg.get("tab_new_auto_download") is not True:
            return 0
        data = self._tab_pending_state()
        items = tab_pending.pending_items(data)
        if not items:
            return 0
        dwell = max(0, int(self.cfg.get("tab_new_auto_download_min_dwell_s") or 0))
        now = time.time()
        due = [x for x in items if now - float(x.get("first_seen") or 0) >= dwell]
        if not due:
            return 0
        require_base = self.cfg.get("tab_new_auto_download_require_base", True) is not False
        followed_only = self.cfg.get("tab_new_auto_download_followed_only") is True
        follows = set()
        if followed_only:
            try:
                for f in self._catalog().follows() or []:
                    if f.get("kind") == "creator":
                        follows.add(str(f.get("ref_id") or "").casefold())
            except Exception:
                pass
        policy = self._related_policy()
        chosen = []
        for entry in due:
            mid = entry["model_id"]
            if self._tab_pending_downloaded(mid):
                tab_pending.decide(data, mid, "queued", reason="local")
                continue
            item, model = self._tab_pending_eval(mid)
            if item is None:
                continue
            if item.get("status") == "local":
                tab_pending.decide(data, mid, "queued", eval=self._tab_pending_summary(item),
                                   reason="local")
                continue
            if item.get("status") != "eligible":
                continue
            if require_base and not related_models._base_allowed(item.get("base_model"), policy, model):
                continue
            if followed_only and str(item.get("creator") or "").casefold() not in follows:
                continue
            chosen.append(mid)
        self._tab_pending_save(data)
        if not chosen:
            return 0
        out = self.tab_pending_download(chosen)
        return int(out.get("added") or 0)
