# -*- coding: utf-8 -*-
"""按 C 站作者批量导入参考图：解析作者链接、分页拉取图片、过滤 NSFW、落盘并登记。

只做纯逻辑与编排；下载与 sqlite 登记由调用方注入（webui.Api 复用参考图库现有链路）。
"""
import concurrent.futures
import json
import os
import re
import threading
import time
import urllib.parse

import reference_library

PAGE_LIMIT = 200
DEFAULT_WORKERS = 3
MAX_WORKERS = 6
MAX_FAILURES = 20
MIN_FREE_BYTES = 200 * 1024 * 1024
NSFW_MODES = ("all", "safe")

_USER_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_RESERVED_USERS = frozenset((
    "account", "settings", "login", "logout", "signup", "register", "models", "images",
    "posts", "collections", "articles", "challenges", "events", "shop", "pricing",
    "creators", "search", "tags", "reviews", "apps", "api", "support", "terms",
    "privacy", "content", "safety", "about", "user", "users", "notifications",
    "messages", "download", "upload", "subscribe", "membership", "buzz",
    "leaderboard", "cosmetics", "generate", "train", "vault", "merch", "affiliates",
    "careers", "brand", "enterprise", "teams",
))
_CIVITAI_HOSTS = frozenset(("civitai.com", "www.civitai.com", "civitai.red", "www.civitai.red"))


def parse_author_ref(value):
    """作者主页链接 / @用户名 / 裸用户名 → 用户名；非法返回 None。

    支持：https://civitai.com/user/6vidit9、https://civitai.red/user/6vidit9/images、
    civitai.com/user/6vidit9（无 scheme）、@6vidit9、6vidit9。
    其他站点、非 /user/<name> 路径、保留路径与非法字符一律拒绝。
    """
    text = str(value or "").strip()
    if not text:
        return None
    if text.startswith("@"):
        text = text[1:].strip()
    if "://" in text or text.lower().startswith(("civitai.com/", "civitai.red/",
                                                 "www.civitai.com/", "www.civitai.red/")):
        raw = text if "://" in text else "https://" + text
        try:
            parts = urllib.parse.urlsplit(raw)
        except ValueError:
            return None
        host = (parts.hostname or "").lower()
        if host not in _CIVITAI_HOSTS:
            return None
        seg = [s for s in parts.path.split("/") if s]
        if any(s in (".", "..") for s in seg):
            return None
        if len(seg) < 2 or seg[0].lower() != "user":
            return None
        name = urllib.parse.unquote(seg[1]).strip()
        if name in (".", ".."):
            return None
    else:
        name = text
    if not _USER_RE.fullmatch(name):
        return None
    if name.lower() in _RESERVED_USERS:
        return None
    return name


def nsfw_bits(item):
    return reference_library.nsfw_bits(item)


def is_safe(item):
    return nsfw_bits(item) < reference_library.NSFW_LEVEL_MIN


def has_generation_meta(item):
    return reference_library.has_generation_meta(item)


def item_matches(item, nsfw_mode="all"):
    """只收图片；safe 模式挡 R 及以上（与参考图库 nsfw=hide 同一门槛）。"""
    if not isinstance(item, dict):
        return False
    if str(item.get("type") or "image").strip().lower() != "image":
        return False
    if str(nsfw_mode or "all").strip().lower() == "safe" and not is_safe(item):
        return False
    return True


def _image_id(item):
    value = item.get("id") if isinstance(item, dict) else None
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _download_error(note):
    reason = str((note or {}).get("reason") or "")
    return {
        "too_large": "原图超过单张上限",
        "too_small": "返回内容过小",
        "not_image": "返回内容不是图片",
        "deadline": "下载超时",
        "error": "网络或读取失败",
    }.get(reason, reason or "下载失败")


def _api_error(exc):
    status = getattr(exc, "status", None)
    if status in (401, 403):
        return ("api_forbidden",
                "Civitai API 拒绝访问（HTTP %d）；请检查 API Key、代理或稍后重试" % status)
    if status == 429:
        return "api_rate_limit", "Civitai API 限流（HTTP 429）；请稍后重试"
    return "api_error", str(exc)[:200] or "Civitai API 请求失败"


def _refresh_progress(state, max_count):
    saved = int(state.get("saved") or 0)
    processed = int(state.get("processed") or 0)
    if max_count > 0:
        state["total"] = max_count
        state["done"] = min(saved, max_count)
    else:
        state["total"] = 0
        state["done"] = processed


def snapshot(state):
    out = dict(state)
    out["failures"] = [dict(row) for row in (state.get("failures") or [])][:MAX_FAILURES]
    out["result"] = dict(state.get("result") or {})
    return out


def import_author(client, lib, root, username, collection="", nsfw_mode="all", max_count=0,
                  download=None, state=None, lock=None, cancel=None, pause_wait=None,
                  workers=DEFAULT_WORKERS, page_limit=PAGE_LIMIT, page_delay=0.5,
                  now_fn=time.time, on_progress=None):
    """按作者分页导入参考图，返回统计 state（与传入的 state 同一对象）。

    - client: CivitaiAPI（需有 get_user_images）
    - lib: reference_library.ReferenceLibrary
    - root: 参考图根目录
    - download(url, dest) -> (ok, note)
    - state/lock: 调用方共享的进度字典与锁（webui 作业中心直接读同一份）
    - cancel: threading.Event；pause_wait() 暂停时阻塞、取消返回 False
    - max_count: 最多新保存多少张（0 = 全部；已存在的跳过不计入）
    """
    if not callable(download):
        raise ValueError("download callback required")
    state = state if isinstance(state, dict) else {}
    lock = lock if lock is not None else threading.Lock()
    cancel = cancel if cancel is not None else threading.Event()
    try:
        max_count = max(0, int(max_count or 0))
    except (TypeError, ValueError):
        max_count = 0
    nsfw_mode = str(nsfw_mode or "all").strip().lower()
    if nsfw_mode not in NSFW_MODES:
        nsfw_mode = "all"
    collection_name = reference_library.sanitize_name(
        collection, reference_library.UNFILED_COLLECTION) or reference_library.UNFILED_COLLECTION
    ens = lib.ensure_collection(collection_name)
    collection_name = ens.get("name") or collection_name
    collection_id = ens.get("id")
    try:
        workers = max(1, min(MAX_WORKERS, int(workers or DEFAULT_WORKERS)))
    except (TypeError, ValueError):
        workers = DEFAULT_WORKERS
    try:
        page_limit = max(1, min(200, int(page_limit or PAGE_LIMIT)))
    except (TypeError, ValueError):
        page_limit = PAGE_LIMIT
    try:
        page_delay = max(0.0, float(page_delay or 0))
    except (TypeError, ValueError):
        page_delay = 0.0

    def emit():
        if on_progress is None:
            return
        try:
            on_progress(snapshot(state))
        except Exception:
            pass

    def update(**fields):
        with lock:
            state.update(fields)
        emit()

    def bump(**deltas):
        with lock:
            for key, value in deltas.items():
                state[key] = int(state.get(key) or 0) + int(value)
            _refresh_progress(state, max_count)
        emit()

    def add_failure(image_id, reason):
        with lock:
            failures = state.setdefault("failures", [])
            if len(failures) < MAX_FAILURES:
                failures.append({"id": image_id, "reason": str(reason)[:200]})
            state["last_error"] = str(reason)[:200]

    def cancelled():
        return bool(cancel is not None and cancel.is_set())

    def wait_pause():
        if pause_wait is None:
            return True
        try:
            return bool(pause_wait())
        except Exception:
            return True

    update(running=True, username=username, collection=collection_name, nsfw=nsfw_mode,
           max_count=max_count, pages=0, scanned=0, saved=0, skipped=0, failed=0,
           no_meta=0, processed=0, total=max_count if max_count > 0 else 0, done=0,
           msg="正在读取作者图片列表…", error="", error_code="", cancelled=False,
           failures=[], last_error="", result={})

    def process_one(item):
        if cancelled() or not wait_pause():
            return
        image_id = _image_id(item)
        if image_id is None:
            add_failure("", "图片 ID 无效")
            bump(failed=1, processed=1)
            return
        url = str(item.get("url") or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            add_failure(image_id, "缺少原图直链")
            bump(failed=1, processed=1)
            return
        params = reference_library.extract_params(item)
        base_family = reference_library.sanitize_name(
            item.get("baseModel"), reference_library.UNTAGGED_BASE) or reference_library.UNTAGGED_BASE
        saved_ts = now_fn()
        rel = reference_library.rel_path_for(
            collection_name, base_family, time.localtime(saved_ts), image_id,
            reference_library.short_title(params.get("prompt")),
            reference_library.ext_for_url(url))
        dest = os.path.join(root, rel)
        try:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
        except OSError as exc:
            add_failure(image_id, "参考图目录不可写: %s" % str(exc)[:120])
            bump(failed=1, processed=1)
            return
        try:
            ok, note = download(url, dest)
        except Exception as exc:
            ok, note = False, {"reason": "error", "error": type(exc).__name__}
        if not ok:
            add_failure(image_id, _download_error(note))
            bump(failed=1, processed=1)
            return
        has_meta = 1 if has_generation_meta(item) else 0
        try:
            reference_library.write_sidecar(dest + ".json", reference_library.build_sidecar(
                item, image_id=image_id, url=url, collection_name=collection_name,
                saved_at=reference_library.now_stamp(saved_ts)))
        except OSError as exc:
            for target in (dest, dest + ".json"):
                try:
                    os.remove(target)
                except OSError:
                    pass
            add_failure(image_id, "sidecar 写入失败: %s" % str(exc)[:120])
            bump(failed=1, processed=1)
            return
        extra = {"pageUrl": "https://civitai.com/images/%d" % image_id, "import": "author"}
        reg = lib.register({
            "image_id": image_id, "path": dest, "collection_id": collection_id,
            "base_model": base_family, "checkpoint": params.get("checkpoint"),
            "loras": params.get("loras"), "prompt": params.get("prompt"),
            "negative": params.get("negative"), "width": item.get("width"),
            "height": item.get("height"), "seed": params.get("seed"),
            "steps": params.get("steps"), "cfg": params.get("cfg"),
            "sampler": params.get("sampler"),
            "username": item.get("username") or username,
            "post_id": item.get("postId"), "source_url": url,
            "nsfw": nsfw_bits(item), "created_at": item.get("createdAt"),
            "saved_at": reference_library.now_stamp(saved_ts), "has_meta": has_meta,
            "extra_json": json.dumps(extra, ensure_ascii=False),
        })
        if not reg.get("ok"):
            for target in (dest, dest + ".json"):
                try:
                    os.remove(target)
                except OSError:
                    pass
            add_failure(image_id, reg.get("msg") or "登记失败")
            bump(failed=1, processed=1)
            return
        bump(saved=1, no_meta=(0 if has_meta else 1), processed=1)

    cursor = ""
    seen = set()
    while True:
        if cancelled():
            update(cancelled=True)
            break
        if not wait_pause():
            update(cancelled=True)
            break
        try:
            data = client.get_user_images(username, cursor=cursor, limit=page_limit)
        except Exception as exc:
            code, text = _api_error(exc)
            update(error=text, error_code=code, msg="读取作者图片列表出错")
            break
        items = data.get("items") if isinstance(data, dict) else []
        if not isinstance(items, list):
            items = []
        with lock:
            state["pages"] = int(state.get("pages") or 0) + 1
            state["scanned"] = int(state.get("scanned") or 0) + len(items)
        pending = []
        for item in items:
            if not item_matches(item, nsfw_mode):
                continue
            image_id = _image_id(item)
            if image_id is None or image_id in seen:
                continue
            seen.add(image_id)
            if lib.get(image_id) is not None:
                bump(skipped=1, processed=1)
                continue
            pending.append(item)
        if pending and max_count > 0:
            with lock:
                remaining = max_count - int(state.get("saved") or 0)
            if remaining <= 0:
                break
            pending = pending[:remaining]
        if pending:
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [pool.submit(process_one, item) for item in pending]
                for future in concurrent.futures.as_completed(futures):
                    try:
                        future.result()
                    except Exception as exc:
                        add_failure("", "处理图片出错: %s" % str(exc)[:120])
                        bump(failed=1, processed=1)
        with lock:
            _refresh_progress(state, max_count)
            state["msg"] = "已保存 %d · 跳过 %d · 出错 %d（第 %d 页）" % (
                int(state.get("saved") or 0), int(state.get("skipped") or 0),
                int(state.get("failed") or 0), int(state.get("pages") or 0))
        emit()
        if cancelled():
            update(cancelled=True)
            break
        if max_count > 0 and int(state.get("saved") or 0) >= max_count:
            break
        meta = data.get("metadata") if isinstance(data, dict) else None
        cursor = str((meta or {}).get("nextCursor") or "") if isinstance(meta, dict) else ""
        if not cursor or not items:
            break
        if page_delay > 0 and cancel.wait(page_delay):
            update(cancelled=True)
            break

    with lock:
        state["running"] = False
        _refresh_progress(state, max_count)
        state["result"] = {
            "saved": int(state.get("saved") or 0), "skipped": int(state.get("skipped") or 0),
            "failed": int(state.get("failed") or 0), "no_meta": int(state.get("no_meta") or 0),
            "pages": int(state.get("pages") or 0), "scanned": int(state.get("scanned") or 0),
            "cancelled": bool(state.get("cancelled")), "error": str(state.get("error") or ""),
        }
        if state.get("error"):
            state["msg"] = "导入出错：%s" % str(state.get("error"))[:160]
        elif state.get("cancelled"):
            state["msg"] = "已停止：已保存 %d · 跳过 %d · 出错 %d" % (
                state["result"]["saved"], state["result"]["skipped"], state["result"]["failed"])
        else:
            state["msg"] = "已保存 %d · 跳过 %d · 出错 %d · 无参数 %d" % (
                state["result"]["saved"], state["result"]["skipped"],
                state["result"]["failed"], state["result"]["no_meta"])
    emit()
    return state
