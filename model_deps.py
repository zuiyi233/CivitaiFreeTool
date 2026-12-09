# -*- coding: utf-8 -*-
"""模型依赖解析：引用 → 本地命中 / 精确 ID / 候选。

纯标准库；不联网、不读模型文件内容、不计算磁盘哈希。索引优先来自
`Api.model_rows`，没有扫描结果时退回一次目录 walk（调用方缓存结果）。

示例媒体摊平（2026-10-29 决策）后帧文件与模型同目录：它们既不进模型索引，也不当依赖引用，
判据统一走 `example_media`（见 `is_example_frame`），历史 `<主干>.images/` 目录继续被剪掉。
"""
import json
import os
import re
import unicodedata
from urllib.parse import parse_qs, urlsplit

import example_media
from comfy_metadata import WEIGHT_SUFFIXES

MAX_REF_LEN = 4096
_WEIGHT_EXT = tuple(sorted(set(WEIGHT_SUFFIXES) | {".sft"}))
# 示例媒体的扩展名清单来自 example_media（命名唯一事实源），这里只拼成集合供判定用。
_MEDIA_EXT = frozenset(example_media.IMAGE_EXTS) | frozenset(example_media.VIDEO_EXTS)
_QUERY_NOISE = re.compile(
    r"(?i)(?:[-_. ](?:fp16|fp32|fp8|bf16|pruned|noema|ema|safetensors|ckpt|pt|pth|gguf|bin|onnx))+$")


def _text(value):
    return unicodedata.normalize("NFC", str(value or "")).strip()


def basename(value):
    """引用里的文件名：去路径、去 URL 前缀；保留扩展名。"""
    text = _text(value).replace("\\", "/")
    if "://" in text:
        try:
            text = urlsplit(text).path
        except ValueError:
            pass
    return text.rsplit("/", 1)[-1].strip()


def ref_name(ref):
    """字符串或资源对象 → 一个可读文件名；无法识别返回空串。"""
    if isinstance(ref, dict):
        for key in ("name", "file", "filename", "modelName", "model_name",
                    "lora", "lora_name", "ckpt_name", "unet_name", "vae_name"):
            value = ref.get(key)
            if isinstance(value, str) and value.strip():
                return basename(value)[:MAX_REF_LEN]
        for key in ("url", "modelUrl", "modelPage", "air", "resource", "urn"):
            value = ref.get(key)
            if isinstance(value, str) and value.strip():
                name = basename(value)
                if name:
                    return name[:MAX_REF_LEN]
        return ""
    if isinstance(ref, str):
        return basename(ref)[:MAX_REF_LEN]
    return ""


def resource_ids(resource):
    """只读明确的模型/版本字段、站点 URL 和 AIR；不把普通数字名字当模型 ID。"""
    if not isinstance(resource, dict):
        return None, None
    model = resource.get("model")
    version = resource.get("modelVersion")
    mid = resource.get("modelId") or resource.get("model_id")
    if mid is None:
        mid = model.get("id") if isinstance(model, dict) else model
    vid = resource.get("modelVersionId") or resource.get("model_version_id") or resource.get("versionId") or resource.get("version_id")
    if vid is None:
        vid = version.get("id") if isinstance(version, dict) else version
    for value in [resource.get(k) for k in ("air", "resource", "urn", "name", "url", "modelUrl", "modelPage")]:
        if not isinstance(value, str):
            continue
        air = re.search(r"urn:air:[^\s:]+:[^\s:]+:civitai:(\d+)@(\d+)", value)
        if air:
            mid = mid or air.group(1)
            vid = vid or air.group(2)
        try:
            parsed = urlsplit(value)
        except ValueError:
            continue
        if parsed.hostname in ("civitai.com", "civitai.red", "www.civitai.com", "www.civitai.red"):
            match = re.match(r"^/models/(\d+)(?:/|$)", parsed.path)
            if match:
                mid = mid or match.group(1)
            query = parse_qs(parsed.query)
            vid = vid or (query.get("modelVersionId") or [None])[0]
            match = re.match(r"^/model-versions/(\d+)(?:/|$)", parsed.path)
            if match:
                vid = vid or match.group(1)
    return (int(mid) if str(mid or "").isdigit() and int(mid) > 0 else None,
            int(vid) if str(vid or "").isdigit() and int(vid) > 0 else None)


def search_query(ref):
    """候选搜索建议词：文件名主干，去掉常见量化/剪枝噪声；用户可在面板里改。"""
    name = ref_name(ref)
    low = name.casefold()
    base = name
    for ext in _WEIGHT_EXT:
        if low.endswith(ext):
            base = name[:-len(ext)]
            break
    base = _QUERY_NOISE.sub("", base).strip(" ._-")
    base = re.sub(r"[_-]+", " ", base)
    return re.sub(r"\s+", " ", base).strip()[:200]


def _sidecar_hash(info, filename):
    if not isinstance(info, dict):
        return ""
    files = info.get("files")
    if not isinstance(files, list):
        return ""
    target = filename.casefold()
    for item in files:
        if not isinstance(item, dict):
            continue
        name = basename(item.get("name") or "")
        if name.casefold() != target:
            continue
        hashes = item.get("hashes")
        if isinstance(hashes, dict):
            value = hashes.get("SHA256") or hashes.get("sha256")
            if isinstance(value, str) and value:
                return value.strip().upper()
    return ""


def _row_entry(row):
    if not isinstance(row, dict):
        return None
    path = _text(row.get("path"))
    name = basename(path) or basename(row.get("name"))
    if not name:
        return None
    info = row.get("info") if isinstance(row.get("info"), dict) else {}
    model = info.get("model") if isinstance(info.get("model"), dict) else {}
    version = info.get("version") if isinstance(info.get("version"), dict) else {}
    model_id = row.get("modelId") or row.get("model_id") or info.get("modelId") or info.get("model_id") or model.get("id")
    version_id = row.get("verId") or row.get("version_id") or info.get("versionId") or info.get("version_id") or version.get("id")
    entry = {
        "path": path,
        "name": name,
        "stem": os.path.splitext(name)[0],
        "model_id": str(model_id).strip() if str(model_id or "").strip().isdigit() else "",
        "version_id": str(version_id).strip() if str(version_id or "").strip().isdigit() else "",
        "type": _text(row.get("type") or info.get("type")),
        "base": _text(row.get("base") or info.get("baseModel") or info.get("base_model")),
        "hash": _sidecar_hash(info, name),
    }
    return entry


def _index_add(index, entry):
    name = entry["name"].casefold()
    stem = entry["stem"].casefold()
    index["by_name"].setdefault(name, []).append(entry)
    index["by_stem"].setdefault(stem, []).append(entry)
    if entry.get("model_id"):
        index["by_model_id"].setdefault(entry["model_id"], []).append(entry)
    if entry.get("version_id"):
        index["by_version_id"].setdefault(entry["version_id"], []).append(entry)
    index["entries"].append(entry)


def empty_index():
    return {"by_name": {}, "by_stem": {}, "by_model_id": {}, "by_version_id": {},
            "entries": []}


def build_index(rows):
    index = empty_index()
    seen = set()
    for row in rows or []:
        entry = _row_entry(row)
        if not entry or entry["path"].casefold() in seen:
            continue
        seen.add(entry["path"].casefold())
        _index_add(index, entry)
    return index


def build_walk_index(roots, max_files=100000):
    """没有扫描结果时的回退：只索引文件名，不读侧车、不算哈希。"""
    index = empty_index()
    seen = set()
    for root in roots or []:
        root = _text(root)
        if not root or not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root, onerror=lambda _e: None):
            # 只剪历史形状 `<主干>.images/`（存量不迁移，进去也只会白走一遍）。摊平后的示例帧
            # 就躺在模型目录里，**不能**改成「名字像帧就剔掉」：`x_image_01.safetensors` 这类真权重
            # 一旦不进索引，依赖面板会把它报成缺失并劝用户重下一个盘上明明有的模型。
            # 帧不被当成模型的判据是下面这条扩展名白名单：示例帧只会是图片或视频扩展名，
            # 与 _WEIGHT_EXT（safetensors/ckpt/pt/pth/gguf/bin/onnx/sft）无交集。
            dirnames[:] = [d for d in dirnames
                           if not d.startswith(".") and not example_media.is_legacy_images_dir(d)]
            for filename in filenames:
                if os.path.splitext(filename)[1].lower() not in _WEIGHT_EXT:
                    continue
                path = os.path.join(dirpath, filename)
                key = path.casefold()
                if key in seen:
                    continue
                seen.add(key)
                _index_add(index, {"path": path, "name": filename,
                                   "stem": os.path.splitext(filename)[0],
                                   "model_id": "", "version_id": "",
                                   "type": "", "base": "", "hash": ""})
                if len(seen) >= max_files:
                    return index
    return index


def _dedup(entries):
    out, seen = [], set()
    for entry in entries or []:
        key = (entry.get("path") or entry.get("name") or "").casefold()
        if key and key not in seen:
            seen.add(key)
            out.append(entry)
    return out


def _candidate_stems(name):
    low = name.casefold()
    out = [low]
    for ext in _WEIGHT_EXT:
        if low.endswith(ext):
            out.append(low[:-len(ext)])
            break
    return out


def match_ref(index, ref):
    """一个引用 → `{local, path, match, ambiguous, paths, search_query, ...}`。"""
    name = ref_name(ref)
    mid, vid = resource_ids(ref if isinstance(ref, dict) else {"url": ref})
    out = {
        "ref": name or (_text(ref)[:MAX_REF_LEN] if isinstance(ref, str) else ""),
        "name": name,
        "local": False,
        "path": "",
        "sha256": "",
        "match": "candidate",
        "ambiguous": False,
        "search_query": search_query(ref) if name else "",
    }
    if mid:
        out["model_id"] = mid
    if vid:
        out["version_id"] = vid
    if isinstance(ref, dict):
        if _text(ref.get("type")):
            out["type"] = _text(ref.get("type"))
        if _text(ref.get("baseModel") or ref.get("base_model")):
            out["base"] = _text(ref.get("baseModel") or ref.get("base_model"))

    entries = []
    if vid:
        entries = index["by_version_id"].get(str(vid), [])
    elif mid:
        entries = index["by_model_id"].get(str(mid), [])
    if not entries and name:
        for stem in _candidate_stems(name):
            entries = index["by_name"].get(stem) or index["by_stem"].get(stem) or []
            if entries:
                break
    entries = _dedup(entries)

    if len(entries) == 1:
        entry = entries[0]
        raw_hash = str(entry.get("hash") or "").strip()
        out.update({"local": True, "path": entry.get("path") or "",
                    "sha256": raw_hash[:16],
                    "sha256_full": raw_hash.lower() if len(raw_hash) == 64 else "",
                    "match": "local"})
        for key in ("type", "base", "model_id", "version_id"):
            if not out.get(key) and entry.get(key):
                out[key] = entry[key]
    elif len(entries) > 1:
        out.update({"ambiguous": True, "match": "ambiguous",
                    "paths": [entry.get("path") or "" for entry in entries]})
        if mid or vid:
            # ID 命中多个文件时仍是「本地有、但有多份」，不能当成缺失去重下。
            out["local"] = True
            out["path"] = entries[0].get("path") or ""
    elif vid:
        out["match"] = "exact"
    elif mid:
        # 只有模型 ID 时版本仍未确定；继续走候选确认，绝不默认最新版。
        out["match"] = "candidate"
        out["hint"] = "只有模型 ID，需要先选择版本"
    return out


def match_refs(index, refs):
    # 保持与输入同序同长：调用方（工作流 UI / AI）按索引回填，不能被空引用打乱。
    return [match_ref(index, ref) for ref in (refs or [])]


def is_example_frame(name):
    """文件名是不是示例帧（摊平后与模型同目录的 `<主干>_image_NN.jpg` / `<主干>_video_NN.mp4`）。

    必须**同时**命中「媒体扩展名」和「帧命名」：`x_image_01.safetensors` 是真权重，名字撞了帧格式，
    把它当成帧会让依赖解析漏掉一个盘上确实存在的模型，进而劝用户重下。"""
    ext = os.path.splitext(str(name or ""))[1].lower()
    if ext not in _MEDIA_EXT:
        return False
    return bool(example_media.parse(name))


def is_model_ref(value):
    name = ref_name(value)
    if not name or len(name) > MAX_REF_LEN:
        return False
    if name.startswith("."):
        return False
    if is_example_frame(name):
        return False
    return True


def media_refs(row):
    """资源库行 → 去重后的模型引用名（checkpoint / loras / models / generation.resources）。"""
    if not isinstance(row, dict):
        return []
    out, seen = [], set()

    def add(value):
        name = ref_name(value)
        if name and is_model_ref(name) and name.casefold() not in seen:
            seen.add(name.casefold())
            out.append(name)

    add(row.get("checkpoint"))
    for key in ("loras_json", "models_json"):
        raw = row.get(key)
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (TypeError, ValueError):
                raw = []
        for value in raw if isinstance(raw, list) else []:
            add(value)
    raw_extra = row.get("extra_json")
    if isinstance(raw_extra, str):
        try:
            raw_extra = json.loads(raw_extra)
        except (TypeError, ValueError):
            raw_extra = {}
    if isinstance(raw_extra, dict):
        inner = raw_extra.get("extra")
        generation = inner.get("generation") if isinstance(inner, dict) else None
        resources = generation.get("resources") if isinstance(generation, dict) else None
        for item in resources if isinstance(resources, list) else []:
            add(item)
    return out
