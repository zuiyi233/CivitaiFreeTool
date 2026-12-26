# -*- coding: utf-8 -*-
"""关联模型发现、底模策略与下载计划（纯逻辑，不直接发网络请求）。

发现层：解析种子链接、模型页 HTML（合集归属 / 推荐资源）、作者系列分组。
决策层：底模白名单、版本选择、本地状态与计划构建。
"""
import re
import time
from datetime import datetime, timezone

DEFAULT_BASE_MODEL_POLICY = {
    "mode": "allow",
    "list": ["Krea 2", "Krea 2 Turbo", "Anima", "Anima Turbo",
             "MOSS Image", "MOSS Image Turbo", "Qwen 2.1", "Qwen 2.1 Turbo",
             "MiniMax H3", "MiniMax H3 Image"],
    "version_pick": "newest_allowed_base",
    "max_age_months": 0,
    "min_downloads": 0,
    "exclude_early_access": True,
}
DEFAULT_PLAN_DEFAULTS = {
    "include_required": True,
    "include_vae": True,
    "include_optional": False,
}
DEFAULT_SITE_BASE = "https://civitai.com"

_MODEL_RE = re.compile(r"civitai\.(?:com|red)/models/(\d+)", re.I)
_COLLECTION_RE = re.compile(r"civitai\.(?:com|red)/collections/(\d+)", re.I)
_AUTHOR_RE = re.compile(r"civitai\.(?:com|red)/(?:user|users)/([^/?#]+)", re.I)
_IMAGE_RE = re.compile(r"civitai\.(?:com|red)/images/(\d+)", re.I)
_DOWNLOAD_RE = re.compile(r"civitai\.(?:com|red)/api/download/models/(\d+)", re.I)

_WEIGHT_TYPES = ("model", "prunedmodel", "diffusionmodel", "unet")
_ATTACHMENT_TYPES = ("trainingdata", "traindata", "config", "archive", "image",
                     "workflow", "inpaintmask", "template", "other")
_WORKFLOW_SUFFIXES = (".zip", ".json", ".7z", ".rar")

# 作者系列分组时忽略的通用标签，避免把 "style"/"anime" 当成系列名。
_TAG_STOPWORDS = frozenset({
    "style", "anime", "character", "lora", "realistic", "illustration", "concept",
    "clothing", "pose", "background", "game", "3d", "portrait", "female", "male",
    "nsfw", "sfw", "art", "digital art", "fanart", "oc", "original", "cute",
    "sexy", "girl", "boy", "woman", "man", "landscape", "scenery", "object",
    "vehicle", "animal", "furry", "mecha", "robot", "fantasy", "sci-fi",
    "horror", "comic", "manga", "cartoon", "painting", "watercolor", "sketch",
    "lineart", "monochrome", "vintage", "retro", "cyberpunk", "photorealistic",
    "semi realistic", "midjourney", "niji", "tumblr", "oldschool", "detailed",
    "stylized", "flat art", "poster", "bold line", "asian", "anime style",
    "artist style", "style lora", "concept art", "digital illustration",
    "semi-realistic", "realism", "photo", "photography", "base model",
})

_SECTION_RE = re.compile(
    r"(Optional Files|Required Resources|Required Files|Recommended Resources)", re.I)
_MODEL_LINK_RE = re.compile(
    r'<a[^>]+href="/models/(\d+)(?:/[^"]*)?"[^>]*>(.*?)</a>', re.S)
_DL_LINK_RE = re.compile(
    r'href="/api/download/models/(\d+)(?:\?[^"]*?fileId=(\d+))?"')
_BADGE_RE = re.compile(r'mantine-Badge-label">([^<]+)<')
_VERSION_FILE_RE = re.compile(r'>([^<>]+)<!-- -->\s*•\s*<!-- -->([^<>]+)<')
_SIZE_RE = re.compile(r'>([\d.]+\s*(?:KB|MB|GB|B))<')
_COLLECTION_LINK_RE = re.compile(
    r'<a[^>]+href="/collections/(\d+)"[^>]*>(.*?)</a>(.{0,400}?)'
    r'Collection(?:\s*<!--\s*-->)?\s*-\s*(\d+)\s+items?', re.S | re.I)
_PREFIX_RE = re.compile(r"^\s*([^:：\-|\[\(【]{1,16}?)\s*(?::|：|\s[-–—]\s|\s\|\s|\[|\(|【)")
_TAG_SPLIT_RE = re.compile(r"[,，\r\n]+")


def _text(value):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(value or ""))).strip()


def _int(value, default=0):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_size_kb(text):
    match = re.search(r"([\d.]+)\s*(KB|MB|GB|B)", str(text or ""), re.I)
    if not match:
        return 0.0
    number = _float(match.group(1))
    unit = match.group(2).upper()
    factor = {"B": 1.0 / 1024, "KB": 1.0, "MB": 1024.0, "GB": 1024.0 * 1024.0}[unit]
    return round(number * factor, 2)


def _parse_time(value):
    raw = str(value or "").strip()
    if not raw:
        return 0.0
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except ValueError:
        return 0.0


def model_url(model_id, site_base=DEFAULT_SITE_BASE):
    base = str(site_base or DEFAULT_SITE_BASE).rstrip("/")
    return "%s/models/%s" % (base, model_id)


def parse_seed(url):
    """把用户输入的链接归类为 model / collection / author / image / unknown。"""
    raw = str(url or "").strip()
    for kind, pattern in (("collection", _COLLECTION_RE), ("model", _MODEL_RE),
                          ("author", _AUTHOR_RE), ("image", _IMAGE_RE),
                          ("download", _DOWNLOAD_RE)):
        match = pattern.search(raw)
        if match:
            return {"kind": kind, "id": match.group(1), "url": raw}
    return {"kind": "unknown", "id": "", "url": raw}


# ---------------- 模型页 HTML 解析 ----------------

def parse_collections(html):
    """模型页里的合集归属：{id, name, item_count}。"""
    out, seen = [], set()
    for match in _COLLECTION_LINK_RE.finditer(str(html or "")):
        cid = match.group(1)
        if cid in seen:
            continue
        seen.add(cid)
        out.append({"id": cid, "name": _text(match.group(2)),
                    "item_count": _int(match.group(4))})
    return out


def _recommended_chunks(html):
    """按 Optional Files / Required Resources 标题切段，返回 (is_required, 段文本)。"""
    text = str(html or "")
    headers = list(_SECTION_RE.finditer(text))
    for index, header in enumerate(headers):
        end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        end = min(end, header.end() + 30000)
        yield header.group(1).lower().startswith("required"), text[header.end():end]


def _parse_recommended_chunk(chunk, is_required):
    links = list(_MODEL_LINK_RE.finditer(chunk))
    items = []
    for index, link in enumerate(links):
        end = links[index + 1].start() if index + 1 < len(links) else len(chunk)
        piece = chunk[link.start():end]
        download = _DL_LINK_RE.search(piece)
        badge = _BADGE_RE.search(piece)
        version_file = _VERSION_FILE_RE.search(piece)
        size = _SIZE_RE.search(piece)
        component = _text(badge.group(1)) if badge else ""
        version_name = _text(version_file.group(1)) if version_file else ""
        file_name = _text(version_file.group(2)) if version_file else ""
        is_vae = component.casefold() == "vae" or "vae" in file_name.casefold()
        items.append({
            "model_id": link.group(1),
            "model_name": _text(link.group(2)),
            "version_id": download.group(1) if download else "",
            "file_id": (download.group(2) or "") if download else "",
            "component_type": component,
            "version_name": version_name,
            "file_name": file_name,
            "size_kb": _parse_size_kb(size.group(1)) if size else 0.0,
            "is_required": bool(is_required),
            "is_vae": bool(is_vae),
            "default_checked": bool(is_required or is_vae),
        })
    return items


def parse_recommended(html):
    """模型页的推荐/必需资源（Optional Files / Required Resources）。"""
    out, seen = [], set()
    for is_required, chunk in _recommended_chunks(html):
        for item in _parse_recommended_chunk(chunk, is_required):
            key = (item["model_id"], item["version_id"], item["file_id"])
            if key in seen:
                continue
            seen.add(key)
            out.append(item)
    return out


def parse_model_page(html):
    return {"collections": parse_collections(html),
            "recommended": parse_recommended(html)}


# ---------------- 底模策略与版本选择 ----------------

def normalize_policy(raw):
    base = dict(DEFAULT_BASE_MODEL_POLICY)
    if isinstance(raw, dict):
        base.update({key: value for key, value in raw.items()
                     if key in DEFAULT_BASE_MODEL_POLICY})
    mode = str(base.get("mode") or "allow").strip().lower()
    base["mode"] = mode if mode in ("allow", "deny", "off") else "allow"
    values = base.get("list")
    if isinstance(values, str):
        values = _TAG_SPLIT_RE.split(values)
    cleaned, seen = [], set()
    for value in values if isinstance(values, (list, tuple)) else []:
        name = str(value or "").strip()
        if name and name.casefold() not in seen:
            seen.add(name.casefold())
            cleaned.append(name)
    base["list"] = cleaned
    pick = str(base.get("version_pick") or "newest_allowed_base").strip()
    base["version_pick"] = pick if pick in ("newest_allowed_base", "latest_only_if_allowed") \
        else "newest_allowed_base"
    base["max_age_months"] = max(0, _int(base.get("max_age_months"), 0))
    base["min_downloads"] = max(0, _int(base.get("min_downloads"), 0))
    base["exclude_early_access"] = bool(base.get("exclude_early_access", True))
    return base


def normalize_plan_defaults(raw):
    base = dict(DEFAULT_PLAN_DEFAULTS)
    if isinstance(raw, dict):
        for key in DEFAULT_PLAN_DEFAULTS:
            if key in raw:
                base[key] = bool(raw[key])
    return base


def _version_time(version):
    return _parse_time(version.get("publishedAt") or version.get("createdAt"))


def _version_downloads(version, model):
    stats = version.get("stats") if isinstance(version.get("stats"), dict) else {}
    if stats.get("downloadCount") is not None:
        return _int(stats.get("downloadCount"))
    model_stats = (model or {}).get("stats") if isinstance((model or {}).get("stats"), dict) else {}
    return _int(model_stats.get("downloadCount"))


def _is_paid(version, model):
    version = version or {}
    model = model or {}
    if str(version.get("availability") or "") in ("EarlyAccess", "Unavailable"):
        return True
    if version.get("paidAccess"):
        return True
    if model.get("hasActivePaidAccess") is True:
        versions = model.get("modelVersions") or []
        latest = versions[0].get("id") if versions and isinstance(versions[0], dict) else None
        if latest is None or str(latest) == str(version.get("id")):
            return True
    return False


def _base_allowed(base_model, policy):
    mode = policy.get("mode") or "allow"
    if mode == "off":
        return True
    allowed = {str(name).casefold() for name in policy.get("list") or []}
    hit = str(base_model or "").casefold() in allowed
    return hit if mode == "allow" else not hit


def choose_version(model, policy, now=None):
    """按策略选版本：默认选「最新且底模在白名单内」的版本。返回 (version|None, reason)。"""
    policy = normalize_policy(policy)
    versions = [v for v in (model or {}).get("modelVersions") or [] if isinstance(v, dict)]
    if not versions:
        return None, "no_versions"
    versions.sort(key=_version_time, reverse=True)
    if policy["version_pick"] == "latest_only_if_allowed":
        versions = versions[:1]
    now = time.time() if now is None else now
    last_reason = "base_not_allowed"
    for version in versions:
        if policy["exclude_early_access"] and _is_paid(version, model):
            last_reason = "paid"
            continue
        if not _base_allowed(version.get("baseModel"), policy):
            last_reason = "base_not_allowed"
            continue
        if policy["max_age_months"]:
            cutoff = now - policy["max_age_months"] * 30 * 86400
            if _version_time(version) and _version_time(version) < cutoff:
                last_reason = "too_old"
                continue
        if policy["min_downloads"] and _version_downloads(version, model) < policy["min_downloads"]:
            last_reason = "low_downloads"
            continue
        return version, "ok"
    return None, last_reason


def _file_kind(file):
    return re.sub(r"[\s_-]", "", str((file or {}).get("type", "Model"))).lower()


def _file_size_kb(file):
    return round(_float((file or {}).get("sizeKB")), 2)


def is_workflow_model(model):
    return str((model or {}).get("type") or "").strip().casefold() == "workflows"


def workflow_files(version):
    """Workflows 类型模型的可下载文件（Archive/Workflow/Other 或 zip/json 附件）。"""
    files = [f for f in (version or {}).get("files") or [] if isinstance(f, dict) and f.get("name")]
    picked = [f for f in files
              if _file_kind(f) in ("archive", "workflow", "other")
              or str(f.get("name") or "").lower().endswith(_WORKFLOW_SUFFIXES)]
    primary = [f for f in picked if f.get("primary")]
    return primary or picked or files


def primary_file(version, model_type=""):
    """版本的主文件：Workflows 取工作流包，其余取权重文件（排除附件）。"""
    files = [f for f in (version or {}).get("files") or [] if isinstance(f, dict) and f.get("name")]
    if not files:
        return None
    if str(model_type or "").strip().casefold() == "workflows":
        return (workflow_files(version) or [None])[0]
    primary = [f for f in files if f.get("primary")] or files
    for pool in (primary, files):
        for file in pool:
            if _file_kind(file) in _WEIGHT_TYPES:
                return file
    for pool in (primary, files):
        for file in pool:
            if _file_kind(file) not in _ATTACHMENT_TYPES and _file_kind(file) != "negative":
                return file
    return primary[0]


def _version_brief(version, model_type=""):
    file = primary_file(version, model_type)
    return {
        "version_id": str(version.get("id") or ""),
        "version_name": str(version.get("name") or ""),
        "base_model": str(version.get("baseModel") or ""),
        "published_at": str(version.get("publishedAt") or version.get("createdAt") or ""),
        "size_kb": _file_size_kb(file) if file else 0.0,
        "file_id": str(file.get("id")) if file and file.get("id") is not None else "",
        "file_name": str(file.get("name") or "") if file else "",
        "file_type": str(file.get("type") or "") if file else "",
        "paid": _is_paid(version, None),
    }


def _local_match(model_id, version_id, local_index):
    entries = (local_index or {}).get(str(model_id)) or []
    if not isinstance(entries, list):
        return None, None
    for entry in entries:
        if str(entry.get("version_id") or "") == str(version_id or ""):
            return entry, entry
    return None, (entries[0] if entries else None)


def evaluate_model(model, policy, local_index=None, kind="model", site_base=DEFAULT_SITE_BASE):
    """把一个模型按策略评估成计划条目（含状态、原因、大小、本地状态）。"""
    model = model if isinstance(model, dict) else {}
    policy = normalize_policy(policy)
    model_id = str(model.get("id") or "")
    model_type = str(model.get("type") or "")
    version, reason = choose_version(model, policy)
    versions = [v for v in model.get("modelVersions") or [] if isinstance(v, dict)]
    versions.sort(key=_version_time, reverse=True)
    briefs = [_version_brief(v, model_type) for v in versions[:20]]
    item = {
        "kind": kind,
        "model_id": model_id,
        "name": str(model.get("name") or ""),
        "type": model_type,
        "creator": str((model.get("creator") or {}).get("username") or "")
        if isinstance(model.get("creator"), dict) else str(model.get("creator") or ""),
        "url": model_url(model_id, site_base),
        "tags": [str(tag) for tag in (model.get("tags") or []) if tag],
        "downloads": _int((model.get("stats") or {}).get("downloadCount")),
        "status": "eligible", "reason": reason,
        "version_id": "", "version_name": "", "base_model": "",
        "published_at": "", "size_kb": 0.0, "file_id": "", "file_name": "",
        "file_type": "", "local_path": "", "local_version_id": "",
        "versions": briefs, "default_checked": False,
    }
    if version is None:
        latest = briefs[0] if briefs else {}
        item.update({
            "status": "skipped_" + ("base" if reason == "base_not_allowed" else
                                    "old" if reason == "too_old" else
                                    "paid" if reason == "paid" else
                                    "other" if reason in ("low_downloads", "no_versions") else "other"),
            "reason": reason,
            "version_name": latest.get("version_name", ""),
            "base_model": latest.get("base_model", ""),
            "published_at": latest.get("published_at", ""),
            "size_kb": latest.get("size_kb", 0.0),
        })
        return item
    brief = _version_brief(version, model_type)
    local_same, local_any = _local_match(model_id, brief["version_id"], local_index)
    item.update(brief)
    item["version_id"] = brief["version_id"]
    if local_same:
        item.update({"status": "local", "reason": "local",
                     "local_path": str(local_same.get("path") or ""),
                     "local_version_id": brief["version_id"]})
    elif local_any:
        item.update({"status": "update_available", "reason": "update",
                     "local_path": str(local_any.get("path") or ""),
                     "local_version_id": str(local_any.get("version_id") or "")})
    item["default_checked"] = item["status"] == "eligible"
    return item


def build_plan(models, policy, local_index=None, kind="model", site_base=DEFAULT_SITE_BASE):
    items = [evaluate_model(model, policy, local_index, kind=kind, site_base=site_base)
             for model in models or [] if isinstance(model, dict)]
    summary = {"total": len(items), "eligible": 0, "local": 0, "update": 0,
               "skipped": 0, "eligible_size_kb": 0.0, "by_base": {}}
    for item in items:
        status = item["status"]
        if status == "eligible":
            summary["eligible"] += 1
            summary["eligible_size_kb"] += _float(item.get("size_kb"))
        elif status == "local":
            summary["local"] += 1
        elif status == "update_available":
            summary["update"] += 1
        else:
            summary["skipped"] += 1
        base = item.get("base_model") or "(unknown)"
        bucket = summary["by_base"].setdefault(base, {"total": 0, "eligible": 0, "skipped": 0})
        bucket["total"] += 1
        bucket["eligible" if status in ("eligible", "update_available") else "skipped"] += 1
    summary["eligible_size_kb"] = round(summary["eligible_size_kb"], 2)
    return {"items": items, "summary": summary}


# ---------------- 作者系列分组 ----------------

def series_prefix(name):
    match = _PREFIX_RE.match(str(name or ""))
    if not match:
        return ""
    prefix = match.group(1).strip()
    return prefix if len(prefix) >= 2 else ""


def _model_tags(model):
    return {str(tag).strip().casefold() for tag in (model or {}).get("tags") or [] if str(tag).strip()}


def group_author_series(models, seed_model=None):
    """把同作者模型分成系列候选：名称前缀 / 共享标签 / 全部作者模型。"""
    models = [m for m in models or [] if isinstance(m, dict)]
    groups = []
    prefixes = {}
    for model in models:
        prefix = series_prefix(model.get("name"))
        if prefix:
            prefixes.setdefault(prefix, []).append(model)
    for prefix, members in sorted(prefixes.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if len(members) >= 3:
            groups.append({"kind": "prefix", "key": "prefix:" + prefix, "name": prefix,
                           "count": len(members), "confidence": "medium"})
    tag_counts = {}
    for model in models:
        for tag in _model_tags(model):
            if len(tag) >= 4 and tag not in _TAG_STOPWORDS:
                tag_counts[tag] = tag_counts.get(tag, 0) + 1
    for tag, count in sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:5]:
        if count >= 3:
            groups.append({"kind": "tag", "key": "tag:" + tag, "name": tag,
                           "count": count, "confidence": "medium"})
    if models:
        groups.append({"kind": "author", "key": "all", "name": "",
                       "count": len(models), "confidence": "low"})
    return groups


def filter_group(models, group):
    models = [m for m in models or [] if isinstance(m, dict)]
    kind = (group or {}).get("kind")
    name = str((group or {}).get("name") or "")
    if kind == "prefix":
        return [m for m in models if series_prefix(m.get("name")) == name]
    if kind == "tag":
        target = name.casefold()
        return [m for m in models if target in _model_tags(m)]
    return models


def collection_fallback_models(author_models, collection_name, seed_model=None, item_count=0):
    """合集条目拿不到时，用同作者 + 标签/前缀做启发式回退。返回 (models, confidence)。"""
    models = [m for m in author_models or [] if isinstance(m, dict)]
    if not models:
        return [], "none"
    target = str(collection_name or "").strip().casefold()
    seed_prefix = series_prefix((seed_model or {}).get("name"))
    picked = []
    for model in models:
        tags = _model_tags(model)
        name = str(model.get("name") or "").casefold()
        if (target and (target in tags or target in name)) or \
                (seed_prefix and series_prefix(model.get("name")) == seed_prefix):
            picked.append(model)
    if not picked:
        return [], "none"
    confidence = "medium"
    if item_count:
        diff = abs(len(picked) - int(item_count))
        confidence = "high" if diff <= max(2, int(item_count) * 0.1) else "low"
    return picked, confidence


def recommended_plan_items(recommended, plan_defaults=None, site_base=DEFAULT_SITE_BASE):
    """把模型页解析出的推荐资源转成计划条目（VAE/必需默认勾选）。"""
    defaults = normalize_plan_defaults(plan_defaults)
    items = []
    for rec in recommended or []:
        if not isinstance(rec, dict):
            continue
        is_required = bool(rec.get("is_required"))
        is_vae = bool(rec.get("is_vae"))
        checked = (is_required and defaults["include_required"]) or \
                  (is_vae and defaults["include_vae"]) or \
                  (not is_required and not is_vae and defaults["include_optional"])
        items.append({
            "kind": "recommended",
            "model_id": str(rec.get("model_id") or ""),
            "version_id": str(rec.get("version_id") or ""),
            "file_id": str(rec.get("file_id") or ""),
            "name": str(rec.get("model_name") or ""),
            "type": str(rec.get("component_type") or ""),
            "component_type": str(rec.get("component_type") or ""),
            "version_name": str(rec.get("version_name") or ""),
            "file_name": str(rec.get("file_name") or ""),
            "size_kb": _float(rec.get("size_kb")),
            "is_required": is_required,
            "is_vae": is_vae,
            "status": "eligible",
            "reason": "required" if is_required else ("vae" if is_vae else "optional"),
            "default_checked": bool(checked),
            "url": model_url(rec.get("model_id"), site_base),
        })
    return items


def normalize_model(model):
    """把 API / tRPC 返回的模型对象整理成统一形状（缺字段补空，不猜数据）。"""
    if not isinstance(model, dict):
        return None
    model_id = model.get("id")
    if model_id is None:
        return None
    creator = model.get("creator")
    if isinstance(creator, dict):
        creator_name = str(creator.get("username") or "")
    else:
        creator_name = str(creator or "")
    versions = []
    for version in model.get("modelVersions") or []:
        if not isinstance(version, dict):
            continue
        versions.append({
            "id": version.get("id"),
            "name": version.get("name") or "",
            "baseModel": version.get("baseModel") or "",
            "publishedAt": version.get("publishedAt") or "",
            "createdAt": version.get("createdAt") or "",
            "availability": version.get("availability") or "",
            "paidAccess": version.get("paidAccess") or None,
            "stats": version.get("stats") if isinstance(version.get("stats"), dict) else {},
            "files": [f for f in version.get("files") or [] if isinstance(f, dict)],
        })
    return {
        "id": model_id,
        "name": str(model.get("name") or ""),
        "type": str(model.get("type") or ""),
        "creator": {"username": creator_name},
        "tags": [str(tag) for tag in model.get("tags") or [] if tag],
        "stats": model.get("stats") if isinstance(model.get("stats"), dict) else {},
        "nsfw": bool(model.get("nsfw")),
        "hasActivePaidAccess": bool(model.get("hasActivePaidAccess")),
        "modelVersions": versions,
    }
