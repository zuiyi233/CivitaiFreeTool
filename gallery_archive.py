# -*- coding: utf-8 -*-
"""下载完成后抓取社区 Gallery 精选（tRPC image.getInfinite）。

规则（用户确认）：按点赞排序取前 20 个不同作者，每个作者在该模型/版本下取前 10 条，
图片 + 视频都取，NSFW 全部保留（browsingLevel=31），落盘到模型同窝。

本模块只做纯逻辑：tRPC 查询、分页收集作者、条目归一化、命名与 manifest 结构；
下载与落盘守卫在 webui.Api._gallery_archive_run（复用现有下载助手与守卫）。
"""
import json
import os
import re
import time
import urllib.parse

import civitai_api

PROCEDURE = "image.getInfinite"
SORT = "Most Reactions"
PERIOD = "AllTime"
BROWSING_LEVEL_ALL = civitai_api.BROWSING_LEVEL_ALL
CDN_BASE = "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA"
PAGE_LIMIT = 100
DEFAULT_TOP_AUTHORS = 20
DEFAULT_PER_AUTHOR = 10
DEFAULT_MAX_PAGES = 5
DEFAULT_META_WORKERS = 4
MANIFEST_SUFFIX = "_gallery.json"
FILE_TAG = "_gallery_"
_IMAGE_EXTS = ("jpg", "jpeg", "png", "webp", "gif", "avif", "bmp")
_VIDEO_EXTS = ("mp4", "webm", "mov", "mkv", "avi")


def _positive_int(value, default=0):
    if isinstance(value, bool) or value is None:
        return default
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    return n if n > 0 else default


def _author_of(item):
    user = item.get("user") if isinstance(item, dict) else None
    if not isinstance(user, dict):
        return ""
    return str(user.get("username") or "").strip()


def _base_payload(model_id, version_id="", browsing_level=BROWSING_LEVEL_ALL):
    payload = {
        "modelId": int(model_id),
        "sort": SORT,
        "period": PERIOD,
        "browsingLevel": int(browsing_level),
    }
    vid = _positive_int(version_id)
    if vid:
        payload["modelVersionId"] = vid
    return payload


def collect_top_authors(client, model_id, version_id="", top_authors=DEFAULT_TOP_AUTHORS,
                        max_pages=DEFAULT_MAX_PAGES, browsing_level=BROWSING_LEVEL_ALL):
    """按点赞排序翻页收集前 top_authors 个不同作者（按首次出现顺序）。不抛错。

    实测：只传 modelId 时排序不生效（返回最新）；带 modelVersionId 才按反应排序。
    第一页 100 条不足 top_authors 个作者时用 nextCursor 继续翻页，最多 max_pages 页。
    """
    out = {"status": "bad_id", "error": "", "authors": [], "pages": 0, "scanned": 0}
    mid = _positive_int(model_id, 0)
    if not mid:
        out["error"] = "模型 ID 无效，未发起 Gallery 请求"
        return out
    want = max(1, _positive_int(top_authors, DEFAULT_TOP_AUTHORS))
    pages = max(1, _positive_int(max_pages, DEFAULT_MAX_PAGES))
    base = _base_payload(mid, version_id, browsing_level)
    base["limit"] = PAGE_LIMIT
    seen = set()
    cursor = None
    for _page in range(pages):
        payload = dict(base)
        if cursor:
            payload["cursor"] = cursor
        res = client.trpc_query(PROCEDURE, payload)
        out["status"] = res.get("status") or "shape"
        out["error"] = res.get("error") or ""
        if out["status"] != "ok":
            break
        data = res.get("data") if isinstance(res.get("data"), dict) else {}
        items = data.get("items") if isinstance(data.get("items"), list) else []
        out["pages"] += 1
        out["scanned"] += len(items)
        for item in items:
            author = _author_of(item)
            if not author or author in seen:
                continue
            seen.add(author)
            out["authors"].append(author)
            if len(out["authors"]) >= want:
                break
        if len(out["authors"]) >= want:
            break
        nxt = data.get("nextCursor")
        if not isinstance(nxt, str) or not nxt.strip():
            break
        cursor = nxt.strip()
    return out


def fetch_author_items(client, model_id, version_id="", author="", limit=DEFAULT_PER_AUTHOR,
                       browsing_level=BROWSING_LEVEL_ALL):
    """取单个作者在该模型/版本下按点赞排序的前 limit 条。不抛错。"""
    out = {"status": "bad_id", "error": "", "items": []}
    mid = _positive_int(model_id, 0)
    name = str(author or "").strip()
    if not mid or not name:
        out["error"] = "模型 ID 或作者为空，未发起 Gallery 请求"
        return out
    payload = _base_payload(mid, version_id, browsing_level)
    payload.update({"username": name, "limit": max(1, _positive_int(limit, DEFAULT_PER_AUTHOR))})
    res = client.trpc_query(PROCEDURE, payload)
    out["status"] = res.get("status") or "shape"
    out["error"] = res.get("error") or ""
    if out["status"] != "ok":
        return out
    data = res.get("data") if isinstance(res.get("data"), dict) else {}
    items = data.get("items") if isinstance(data.get("items"), list) else []
    wanted = name.casefold()
    out["items"] = [it for it in items
                    if isinstance(it, dict)
                    and (not _author_of(it) or _author_of(it).casefold() == wanted)]
    return out


def _ext_for(name, kind):
    text = str(name or "")
    ext = text.rsplit(".", 1)[-1].lower() if "." in text else ""
    allowed = _VIDEO_EXTS if kind == "video" else _IMAGE_EXTS
    if ext in allowed:
        return "jpg" if ext == "jpeg" else ext
    return "mp4" if kind == "video" else "jpg"


def normalize_item(item, author="", site_base="https://civitai.com"):
    """tRPC 条目 → 归一化 dict（CDN 直链 / 页面链接 / 作者 / 点赞 / 类型 / 尺寸 / NSFW）。

    文件直链实测：`https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/<uuid>/original=true/<文件名>`，
    文件名必须 URL 编码（视频名可能带空格，不编码 urllib 会报 control characters）。
    """
    item = item if isinstance(item, dict) else {}
    kind = "video" if str(item.get("type") or "").strip().lower() == "video" else "image"
    name = str(item.get("name") or "").strip()
    uuid = str(item.get("url") or "").strip()
    media_url = ""
    if uuid and name:
        media_url = "%s/%s/original=true/%s" % (CDN_BASE, uuid, urllib.parse.quote(name, safe=""))
    stats = item.get("stats") if isinstance(item.get("stats"), dict) else {}
    metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
    image_id = item.get("id")
    base = str(site_base or "https://civitai.com").rstrip("/")
    return {
        "id": image_id,
        "type": kind,
        "author": str(author or _author_of(item) or "").strip(),
        "name": name,
        "url": media_url,
        "media_uuid": media_uuid(media_url) if media_url else "",
        "ext": _ext_for(name, kind),
        "width": _positive_int(item.get("width"), 0),
        "height": _positive_int(item.get("height"), 0),
        "nsfw_level": _positive_int(item.get("nsfwLevel"), 0),
        "likes": _positive_int(stats.get("likeCountAllTime"), 0),
        "hearts": _positive_int(stats.get("heartCountAllTime"), 0),
        "comments": _positive_int(stats.get("commentCountAllTime"), 0),
        "views": _positive_int(stats.get("viewCountAllTime"), 0),
        "size": _positive_int(metadata.get("size"), 0),
        "duration": metadata.get("duration") or 0,
        "created_at": str(item.get("createdAt") or ""),
        "post_id": item.get("postId"),
        "page_url": ("%s/images/%s" % (base, image_id)) if image_id else "",
    }


def _query_author_items(client, model_id, version_id, authors, per, browsing_level,
                        client_factory=None, author_workers=DEFAULT_META_WORKERS):
    """逐作者取前 per 条：有 client_factory 时按 author_workers 并发（每线程独立客户端），
    结果顺序与 authors 一致；没有工厂或只 1 个作者时串行用传入的 client。"""
    if not authors:
        return []
    workers = max(1, _positive_int(author_workers, DEFAULT_META_WORKERS))
    if client_factory is None or workers <= 1 or len(authors) == 1:
        return [fetch_author_items(client, model_id, version_id, author, limit=per,
                                   browsing_level=browsing_level) for author in authors]
    import concurrent.futures

    def query(author):
        try:
            return fetch_author_items(client_factory(), model_id, version_id, author,
                                      limit=per, browsing_level=browsing_level)
        except Exception as exc:
            return {"status": "error", "error": str(exc)[:160], "items": []}

    with concurrent.futures.ThreadPoolExecutor(
            max_workers=min(workers, len(authors)),
            thread_name_prefix="cft-gallery-meta") as pool:
        return list(pool.map(query, authors))


def fetch_gallery(client, model_id, version_id="", top_authors=DEFAULT_TOP_AUTHORS,
                  per_author=DEFAULT_PER_AUTHOR, max_pages=DEFAULT_MAX_PAGES,
                  browsing_level=BROWSING_LEVEL_ALL, include_videos=True,
                  site_base="https://civitai.com", client_factory=None,
                  author_workers=DEFAULT_META_WORKERS):
    """收集前 top_authors 个不同作者 × 每人前 per_author 条（图片+视频）。不抛错。

    client_factory 给定时逐作者查询并发执行（每个作者一条 tRPC query 约 1–2s，
    串行 20 个作者要 30–60s；并发数由 author_workers 控制，默认 4）。"""
    out = {"status": "bad_id", "error": "", "authors": [], "pages": 0, "scanned": 0,
           "author_status": {}, "items": []}
    first = collect_top_authors(client, model_id, version_id, top_authors=top_authors,
                                max_pages=max_pages, browsing_level=browsing_level)
    out.update(status=first["status"], error=first["error"], pages=first["pages"],
               scanned=first["scanned"], authors=list(first["authors"]))
    if first["status"] != "ok":
        return out
    per = max(1, _positive_int(per_author, DEFAULT_PER_AUTHOR))
    seen_ids = set()
    results = _query_author_items(client, model_id, version_id, out["authors"], per,
                                  browsing_level, client_factory, author_workers)
    for author, res in zip(out["authors"], results):
        out["author_status"][author] = res["status"]
        if res["status"] != "ok":
            if not out["error"]:
                out["error"] = res.get("error") or ""
            continue
        taken = 0
        for raw in res["items"]:
            if taken >= per:
                break
            norm = normalize_item(raw, author=author, site_base=site_base)
            if not norm["url"]:
                continue
            if norm["type"] == "video" and not include_videos:
                continue
            key = norm["id"] if norm["id"] is not None else norm["url"]
            if key in seen_ids:
                continue
            seen_ids.add(key)
            norm["index"] = len(out["items"]) + 1
            out["items"].append(norm)
            taken += 1
    return out


def gallery_filename(trunk, index, ext):
    """落盘文件名：`<主干>_gallery_001.jpg` / `<主干>_gallery_001.mp4`（与示例帧 `_image_NN` 区分）。"""
    return "%s%s%03d.%s" % (trunk, FILE_TAG, int(index), str(ext or "jpg").lstrip("."))


def is_gallery_suffix(text):
    """「主干之后那一段」是不是 Gallery 产物：`_gallery.json` 或 `_gallery_NNN.<媒体扩展名>`。"""
    s = str(text or "")
    if s == MANIFEST_SUFFIX:
        return True
    if not s.startswith(FILE_TAG):
        return False
    stem, dot, ext = s[len(FILE_TAG):].partition(".")
    return bool(dot and stem.isdigit() and ext.lower() in (_IMAGE_EXTS + _VIDEO_EXTS))


def collect_sidecars(model_path):
    """模型同窝里的 Gallery 产物：返回 [(绝对路径, 主干之后的后缀)]。

    后缀形如 `_gallery.json` / `_gallery_001.jpg`，与 model_archive 的「清单存后缀、
    恢复按主干拼回」口径一致；改名/移动/归档时跟着模型一起走。
    """
    path = str(model_path or "")
    base = os.path.splitext(path)[0]
    directory = os.path.dirname(base) or "."
    trunk = os.path.basename(base)
    if not trunk:
        return []
    out = []
    manifest = base + MANIFEST_SUFFIX
    if os.path.lexists(manifest):
        out.append((manifest, MANIFEST_SUFFIX))
    prefix = trunk + FILE_TAG
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return out
    for name in names:
        if not name.startswith(prefix):
            continue
        suffix = name[len(trunk):]
        if not is_gallery_suffix(suffix):
            continue
        full = os.path.join(directory, name)
        if os.path.isfile(full):
            out.append((full, suffix))
    return out


def build_manifest(model_id, version_id="", authors=None, items=None, fetched_at=None,
                   top_authors=DEFAULT_TOP_AUTHORS, per_author=DEFAULT_PER_AUTHOR,
                   browsing_level=BROWSING_LEVEL_ALL, include_videos=True, status="ok",
                   error="", source="civitai", site_base="https://civitai.com"):
    """`<主干>_gallery.json` 清单：作者顺序 + 每条的作者/点赞/页面链接/落盘文件/状态。

    `source` / `site_base` / `model_url` / `version_url` 是给下游适配器用的来源字段
    （契约见 docs/gallery-remote-artifact-contract.md）。"""
    mid = str(model_id or "")
    vid = str(version_id or "")
    base = str(site_base or "https://civitai.com").rstrip("/")
    return {
        "v": 1,
        "source": str(source or "civitai"),
        "site_base": base,
        "model_id": mid,
        "version_id": vid,
        "model_url": ("%s/models/%s" % (base, mid)) if mid else "",
        "version_url": ("%s/models/%s?modelVersionId=%s" % (base, mid, vid)) if mid and vid else "",
        "fetched_at": float(fetched_at if fetched_at is not None else time.time()),
        "procedure": PROCEDURE,
        "sort": SORT,
        "period": PERIOD,
        "browsing_level": int(browsing_level),
        "top_authors": int(top_authors),
        "per_author": int(per_author),
        "include_videos": bool(include_videos),
        "status": status,
        "error": str(error or "")[:300],
        "authors": list(authors or []),
        "items": list(items or []),
    }


# ---------------------------------------------------------------- 跨模型去重索引
# 同一张图/同一个视频常出现在多个模型的社区 Gallery 里（同一 C 站 image id，或同一媒体 uuid）。
# 索引记录「id / uuid → 已落盘的本地文件」，归档时命中就硬链接/复制过去，不再重复下载。

INDEX_VERSION = 1
_URL_UUID_RE = re.compile(r"image\.civitai\.com/[^/]+/([0-9a-fA-F-]{36})/")


def media_uuid(url):
    """CDN 直链里的媒体 uuid（同一媒体文件在不同模型下的直链 uuid 相同）。"""
    m = _URL_UUID_RE.search(str(url or ""))
    return m.group(1).lower() if m else ""


def item_keys(item):
    """条目的去重键：C 站 image id（主）+ 媒体 uuid（兜底）。"""
    item = item if isinstance(item, dict) else {}
    keys = []
    image_id = item.get("id")
    if image_id is not None and str(image_id).strip():
        keys.append("id:" + str(image_id).strip())
    uuid = media_uuid(item.get("url"))
    if uuid:
        keys.append("uuid:" + uuid)
    return keys


def new_index():
    return {"v": INDEX_VERSION, "items": {}}


def load_index(path):
    """读去重索引；缺失/损坏回空索引（索引只是加速缓存，丢了最多多下一次）。"""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return new_index()
    if not isinstance(data, dict) or not isinstance(data.get("items"), dict):
        return new_index()
    data["v"] = INDEX_VERSION
    return data


def save_index(path, index):
    """原子落盘（同目录 .tmp + os.replace）。"""
    tmp = path + ".tmp"
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(index, fh, ensure_ascii=False)
        os.replace(tmp, path)
        return True
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False


def index_lookup(index, item):
    """按 id / uuid 查已落盘副本；文件不在了就当没命中。"""
    items = (index or {}).get("items") or {}
    for key in item_keys(item):
        hit = items.get(key)
        if not isinstance(hit, dict):
            continue
        path = str(hit.get("path") or "")
        if not path:
            continue
        try:
            ok = os.path.isfile(path) and os.path.getsize(path) > 0
        except OSError:
            ok = False
        if ok:
            return hit
    return None


def index_record(index, item, path, size=0):
    """记录已落盘副本（id / uuid 两个键都写）。返回写入的条目。"""
    items = index.setdefault("items", {})
    entry = {"path": os.path.abspath(str(path)), "size": int(size or 0),
             "type": str((item or {}).get("type") or "image"),
             "url": str((item or {}).get("url") or ""), "at": time.time()}
    for key in item_keys(item):
        items[key] = entry
    return entry


def seed_index_from_manifest(index, manifest_path):
    """把已有 `_gallery.json` 里落盘过的条目补进索引（老归档也能被去重命中）。返回新增条数。"""
    try:
        with open(manifest_path, "r", encoding="utf-8") as fh:
            manifest = json.load(fh)
    except (OSError, ValueError):
        return 0
    if not isinstance(manifest, dict):
        return 0
    directory = os.path.dirname(os.path.abspath(manifest_path))
    added = 0
    for item in manifest.get("items") or []:
        if not isinstance(item, dict):
            continue
        if item.get("status") not in ("downloaded", "downscaled", "exists", "duplicate"):
            continue
        name = str(item.get("file") or "")
        if not name:
            continue
        fp = os.path.join(directory, name)
        try:
            size = os.path.getsize(fp)
        except OSError:
            continue
        if size <= 0:
            continue
        before = len(index.setdefault("items", {}))
        index_record(index, item, fp, size)
        if len(index["items"]) > before:
            added += 1
    return added
