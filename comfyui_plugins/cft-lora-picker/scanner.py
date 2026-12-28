# -*- coding: utf-8 -*-
"""扫描 ComfyUI loras 目录，解析 .civitai.info 侧车，产出选择器数据。

约定（与桌面端 model_manager 的侧车白名单一致）：
  `<主干>.civitai.info`  完整 C 站元数据 JSON；
  `<主干>.json`          桌面端归档 JSON（description/activation_text 等，详情面用）；
  `<主干>_评论.txt`      桌面端下载归档的评论全文（/cft/detail 按需读）；
  `<主干>.<ext>` / `<主干>.preview.*` / `<主干>.cover.*`  本地封面；
  `<主干>_image_NN.*`    摊平到窝里的示例帧；
  `<主干>_gallery_NNN.*` 桌面端社区 Gallery 精选归档（清单 `<主干>_gallery.json`）；
  `<主干>.images/`       桌面端详情画廊目录。

列表真源是 `folder_paths.get_filename_list("loras")`——lora_name 必须与
LoraLoader 接受的相对路径完全一致，不能自己重新扫盘。
"""

import glob
import json
import os
import re
import threading
import time

import folder_paths

_LOCK = threading.Lock()
_MEMO = {}          # rel -> {"sig_key": str, "entry": {...}}
_INDEX_NAME = "scan_index.json"
_INDEX_LOADED = False
_SAVE_AT = {"at": 0.0}
_FRAME_RE = re.compile(r"_image_\d+\.(jpg|jpeg|png|webp|gif)$", re.I)
_GALLERY_RE = re.compile(r"_gallery_\d+\.(jpg|jpeg|png|webp|gif)$", re.I)
_COVER_EXTS = ("png", "jpg", "jpeg", "webp")

_WEIGHT_EXTS = (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".onnx", ".sft")
_QUANT_NOISE = re.compile(r"(?i)(?:[-_. ](?:fp16|fp32|fp8|bf16|int8|int4|pruned|noema|ema))+$")
_CJK = re.compile(r"[\u3400-\u9fff]")


def _index_path():
    """冷启动索引落点：插件状态目录（拿不到就退回插件 data/）。"""
    try:
        from . import state
        return os.path.join(state.data_dir(), _INDEX_NAME)
    except Exception:
        return os.path.join(os.path.dirname(__file__), "data", _INDEX_NAME)


def _sig_key(sig):
    return json.dumps(sig, ensure_ascii=False, default=str)


def _load_index():
    """导入后第一次扫描时把上次的解析结果读回来；签名不符的条目会在 list_loras 里重算。"""
    global _INDEX_LOADED
    if _INDEX_LOADED:
        return
    _INDEX_LOADED = True
    try:
        with open(_index_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return
    rows = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(rows, dict):
        return
    for rel, memo in rows.items():
        if isinstance(memo, dict) and memo.get("sig_key") and isinstance(memo.get("entry"), dict):
            _MEMO[str(rel)] = memo


def _save_index():
    """最多每 5 秒落一次盘；写失败只影响下次冷启动，不影响本次结果。"""
    now = time.monotonic()
    if now - _SAVE_AT["at"] < 5.0:
        return
    _SAVE_AT["at"] = now
    path = _index_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"v": 1, "entries": _MEMO}, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass


def _has_cjk(value):
    return bool(_CJK.search(str(value or "")))


def _alias_key(value):
    """与桌面端 name_alias.norm_key 同一口径：去路径/扩展名/量化后缀，分隔符归一，忽略大小写。"""
    text = str(value or "").replace("\\", "/").rsplit("/", 1)[-1]
    low = text.casefold()
    for ext in _WEIGHT_EXTS:
        if low.endswith(ext):
            text = text[:-len(ext)]
            break
    text = _QUANT_NOISE.sub("", text)
    text = re.sub(r"[_\-]+", " ", text)
    return re.sub(r"\s+", " ", text).strip().casefold()[:240]

# 选择器不解释这些字段的语义，只做透传；解析失败的字段一律回退为空值。


def _parse_info(trunk):
    """读 `<主干>.civitai.info`，只挑选择器用得到的字段；读不动就当没有。"""
    out = {"display": "", "base": "", "tags": [], "words": [], "creator": "",
           "dl": 0, "model_id": None, "url": "", "remote_imgs": [], "nsfw": False,
           "description": "", "description_zh": "", "activation_text": "",
           "origin_files": []}
    path = trunk + ".civitai.info"
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            d = None
        if isinstance(d, dict):
            out["display"] = str(d.get("name") or "")[:120]
            out["base"] = str(d.get("baseModel") or "")[:60]
            tags = d.get("tags")
            if isinstance(tags, list):
                out["tags"] = [str(t) for t in tags[:12] if isinstance(t, str)]
            words = d.get("trainedWords")
            if isinstance(words, list):
                out["words"] = [str(w) for w in words[:8] if isinstance(w, str)]
            out["creator"] = str(d.get("creator") or "")[:80]
            stats = d.get("stats") if isinstance(d.get("stats"), dict) else {}
            out["dl"] = int(stats.get("downloadCount") or 0)
            out["model_id"] = d.get("modelId") if isinstance(d.get("modelId"), int) else None
            out["url"] = str(d.get("url") or "")[:200]
            files = d.get("files")
            if isinstance(files, list):
                # 下载时的原始文件名：本地改名（尤其是翻译成中文）后，这就是工作流里最常见的引用名。
                out["origin_files"] = [str(i.get("name"))[:200] for i in files[:8]
                                       if isinstance(i, dict) and i.get("name")]
            # C 站模型级 NSFW 标记（bool），与桌面端 reverse_parse 的口径一致；不做二次审查
            out["nsfw"] = bool(d.get("nsfw"))
            imgs = d.get("images")
            if isinstance(imgs, list):
                # 只收静态图；视频帧/海报的补图链路桌面端更专业，插件不重复
                out["remote_imgs"] = [str(i.get("url")) for i in imgs[:24]
                                      if isinstance(i, dict) and i.get("type") == "image"
                                      and isinstance(i.get("url"), str)]
    _parse_json_sidecar(trunk, out)
    return out


def _parse_cft_sidecar(trunk):
    """读 `<主干>.cft.json`（桌面端改名/翻译留下的对照数据）；缺失/损坏返回空字典。

    与桌面端 name_alias 模块共用同一份契约，但插件不依赖桌面端在运行：
    只要文件在盘上，英文旧名 → 本地中文文件的对应关系就成立。"""
    path = trunk + ".cft.json"
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _sidecar_sig(full):
    """对照侧车的签名：改名/翻译后条目必须失效重读，不能只盯模型文件 mtime。"""
    try:
        st = os.stat(os.path.splitext(full)[0] + ".cft.json")
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _parse_json_sidecar(trunk, out):
    """读 `<主干>.json` 伴生侧车（桌面端下载时写的归档 JSON），就地补
    description（截 2000 字）与 activation_text（截 500 字）。
    字段名空格/下划线两种变体都试（桌面端不同时期写法不同）；读不动就当没有。"""
    path = trunk + ".json"
    if not os.path.isfile(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return
    if not isinstance(d, dict):
        return
    out["description"] = str(d.get("description") or "")[:2000]
    out["description_zh"] = str(d.get("description_zh") or "")[:2000]
    act = d.get("activation text") or d.get("activation_text") or ""
    out["activation_text"] = str(act)[:500]


def _gallery_previews(trunk):
    """社区 Gallery 归档里的图片预览（`<主干>_gallery_NNN.jpg`）。

    清单 `<主干>_gallery.json` 优先（按 items 顺序，只取已落盘的图片条目；视频跳过——
    预览条只吃图片）；清单缺失/损坏时退回 glob。"""
    manifest = trunk + "_gallery.json"
    out = []
    try:
        with open(manifest, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        items = data.get("items") if isinstance(data, dict) else None
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("file") or "")
            if not name or not _GALLERY_RE.search(name):
                continue
            full = os.path.join(os.path.dirname(trunk), name)
            if os.path.isfile(full):
                out.append(full)
    except (OSError, ValueError):
        out = []
    if not out:
        out = sorted(p for p in glob.glob(glob.escape(trunk) + "_gallery_*.*")
                     if _GALLERY_RE.search(p))
    return out


def _local_previews(trunk):
    """本地封面候选，按优先级排好序的绝对路径列表。"""
    found = []
    for ext in _COVER_EXTS:
        p = "%s.preview.%s" % (trunk, ext)
        if os.path.isfile(p):
            found.append(p)
            break
    for ext in _COVER_EXTS:
        p = "%s.cover.%s" % (trunk, ext)
        if os.path.isfile(p):
            found.append(p)
            break
    for ext in _COVER_EXTS:
        p = "%s.%s" % (trunk, ext)
        if os.path.isfile(p):
            found.append(p)
            break
    frames = sorted(p for p in glob.glob(glob.escape(trunk) + "_image_*.*")
                    if _FRAME_RE.search(p))
    found.extend(frames)
    img_dir = trunk + ".images"
    if os.path.isdir(img_dir):
        first = sorted(p for p in glob.glob(os.path.join(img_dir, "*"))
                       if p.lower().endswith(_COVER_EXTS))
        if first:
            found.append(first[0])
    found.extend(_gallery_previews(trunk))
    # 去重保序
    seen, uniq = set(), []
    for p in found:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq[:16]


def _entry(rel, full):
    """一个 LoRA 的选择器条目。rel 是 ComfyUI 的 lora_name（正斜杠相对路径）。"""
    trunk = os.path.splitext(full)[0]
    stem = os.path.basename(trunk)
    info = _parse_info(trunk)
    cft = _parse_cft_sidecar(trunk)
    name_zh = str(cft.get("name_zh") or "")[:120]
    # 对照名：工作流作者可能用 C 站名、原始下载名或改名前的旧名来引用这个文件。
    aliases, seen = [], {rel.casefold(), stem.casefold()}
    for value in [info["display"]] + list(info["origin_files"]) + list(cft.get("aliases") or []) + [name_zh]:
        text = str(value or "").strip()
        if not text or text.casefold() in seen:
            continue
        seen.add(text.casefold())
        aliases.append(text[:200])
    st = os.stat(full)
    return {
        "name": rel,
        "file": stem,
        "display": info["display"] or stem,
        "name_zh": name_zh,
        "display_zh": name_zh or (stem if _has_cjk(stem) else ""),
        "aliases": aliases[:16],
        "nest": os.path.basename(os.path.dirname(full)),
        "base": info["base"],
        "tags": info["tags"],
        "words": info["words"],
        "creator": info["creator"],
        "dl": info["dl"],
        "model_id": info["model_id"],
        "url": info["url"],
        "nsfw": info["nsfw"],
        "size_mb": round(st.st_size / 1e6, 1),
        "mtime": st.st_mtime,
        "has_info": os.path.isfile(trunk + ".civitai.info"),
        "description": info["description"],
        "description_zh": info["description_zh"],
        "activation_text": info["activation_text"],
        "has_comments": os.path.isfile(trunk + "_评论.txt"),
        "n_local_imgs": len(_local_previews(trunk)),
        "n_gallery": len(_gallery_previews(trunk)),
        "n_remote_imgs": len(info["remote_imgs"]),
        "_trunk": trunk,
        "_remote": info["remote_imgs"],
    }


def list_loras():
    """全部 LoRA 条目（缓存；侧车或权重变化才重新解析单个条目）。"""
    _load_index()
    with _LOCK:
        names = folder_paths.get_filename_list("loras")
        live = set()
        result = []
        dirty = False
        for rel in names:
            # 批量试跑按需拉取的缓存文件（cfttest_*）不进入选择器库，避免污染 LoRA 列表
            if os.path.basename(rel).startswith("cfttest_"):
                continue
            full = folder_paths.get_full_path("loras", rel)
            if not full:
                continue
            live.add(rel)
            st = os.stat(full)
            sig = (st.st_mtime, st.st_size, _sidecar_sig(full))
            sig_key = _sig_key(sig)
            memo = _MEMO.get(rel)
            if memo is None or memo.get("sig_key") != sig_key:
                memo = {"sig_key": sig_key, "entry": _entry(rel, full)}
                _MEMO[rel] = memo
                dirty = True
            result.append(memo["entry"])
        for gone in [k for k in _MEMO if k not in live]:
            del _MEMO[gone]
            dirty = True
        result.sort(key=lambda e: e["display"].lower())
        if dirty:
            _save_index()
        return result


def resolve(rel):
    """rel → 校验后的绝对路径；不在 loras 落点内一律 None（防穿越）。"""
    full = folder_paths.get_full_path("loras", rel)
    if not full or not os.path.isfile(full):
        return None
    return full


def entry_for(rel):
    """rel → 单个选择器条目（复用 list_loras 的 _MEMO 缓存；不在 loras 落点内回 None）。
    /cft/detail 按需取单条用，不必全量 list_loras；文件或侧车变化时按签名重算。"""
    full = resolve(rel)
    if not full:
        return None
    try:
        st = os.stat(full)
        sig_key = _sig_key((st.st_mtime, st.st_size, _sidecar_sig(full)))
    except OSError:
        return None
    with _LOCK:
        memo = _MEMO.get(rel)
    if memo is None or memo.get("sig_key") != sig_key:
        memo = {"sig_key": sig_key, "entry": _entry(rel, full)}
        with _LOCK:
            _MEMO[rel] = memo
    return memo["entry"]


def entry_sig(rel):
    """rel → 当前条目签名（与 list_loras 的 sig_key 同口径）；文件不在落点内回 None。"""
    full = resolve(rel)
    if not full:
        return None
    try:
        st = os.stat(full)
    except OSError:
        return None
    return _sig_key((st.st_mtime, st.st_size, _sidecar_sig(full)))


def alias_index():
    """对照名 → [lora_name]：当前文件名、C 站名、原始下载名、改名旧名、中文译名。

    只给「精确文件名找不到」的引用兜底；调用方必须要求唯一命中，
    多个候选时显式报错，绝不替用户猜一个。"""
    index = {}
    for entry in list_loras():
        values = [entry.get("name"), entry.get("display"), entry.get("name_zh"),
                  entry.get("display_zh")]
        values.extend(entry.get("aliases") or [])
        for value in values:
            key = _alias_key(value)
            if key:
                index.setdefault(key, []).append(entry["name"])
    return index


def resolve_alias(name):
    """一个引用名 → 本地 lora_name 列表（唯一命中才算成功；保持首次出现顺序）。"""
    key = _alias_key(name)
    if not key:
        return []
    return list(dict.fromkeys(alias_index().get(key) or []))


def preview_sources(rel):
    """某个 LoRA 的全部预览来源：(本地绝对路径列表, 远程 URL 列表)。"""
    with _LOCK:
        memo = _MEMO.get(rel)
    if memo is None:
        full = resolve(rel)
        if not full:
            return [], []
        memo = {"sig_key": None, "entry": _entry(rel, full)}
        with _LOCK:
            _MEMO[rel] = memo
    e = memo["entry"]
    return _local_previews(e["_trunk"]), e["_remote"]
