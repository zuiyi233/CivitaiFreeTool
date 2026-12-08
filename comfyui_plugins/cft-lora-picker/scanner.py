# -*- coding: utf-8 -*-
"""扫描 ComfyUI loras 目录，解析 .civitai.info 侧车，产出选择器数据。

约定（与桌面端 model_manager 的侧车白名单一致）：
  `<主干>.civitai.info`  完整 C 站元数据 JSON；
  `<主干>.json`          桌面端归档 JSON（description/activation_text 等，详情面用）；
  `<主干>_评论.txt`      桌面端下载归档的评论全文（/cft/detail 按需读）；
  `<主干>.<ext>` / `<主干>.preview.*` / `<主干>.cover.*`  本地封面；
  `<主干>_image_NN.*`    摊平到窝里的示例帧；
  `<主干>.images/`       桌面端详情画廊目录。

列表真源是 `folder_paths.get_filename_list("loras")`——lora_name 必须与
LoraLoader 接受的相对路径完全一致，不能自己重新扫盘。
"""

import glob
import json
import os
import re
import threading

import folder_paths

_LOCK = threading.Lock()
_MEMO = {}          # rel -> {"sig": (mtime, size), "entry": {...}}
_FRAME_RE = re.compile(r"_image_\d+\.(jpg|jpeg|png|webp|gif)$", re.I)
_COVER_EXTS = ("png", "jpg", "jpeg", "webp")

# 选择器不解释这些字段的语义，只做透传；解析失败的字段一律回退为空值。


def _parse_info(trunk):
    """读 `<主干>.civitai.info`，只挑选择器用得到的字段；读不动就当没有。"""
    out = {"display": "", "base": "", "tags": [], "words": [], "creator": "",
           "dl": 0, "model_id": None, "url": "", "remote_imgs": [], "nsfw": False,
           "description": "", "activation_text": ""}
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
    act = d.get("activation text") or d.get("activation_text") or ""
    out["activation_text"] = str(act)[:500]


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
    # 去重保序
    seen, uniq = set(), []
    for p in found:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq[:8]


def _entry(rel, full):
    """一个 LoRA 的选择器条目。rel 是 ComfyUI 的 lora_name（正斜杠相对路径）。"""
    trunk = os.path.splitext(full)[0]
    stem = os.path.basename(trunk)
    info = _parse_info(trunk)
    st = os.stat(full)
    return {
        "name": rel,
        "file": stem,
        "display": info["display"] or stem,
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
        "activation_text": info["activation_text"],
        "has_comments": os.path.isfile(trunk + "_评论.txt"),
        "n_local_imgs": len(_local_previews(trunk)),
        "n_remote_imgs": len(info["remote_imgs"]),
        "_trunk": trunk,
        "_remote": info["remote_imgs"],
    }


def list_loras():
    """全部 LoRA 条目（缓存；侧车或权重变化才重新解析单个条目）。"""
    with _LOCK:
        names = folder_paths.get_filename_list("loras")
        live = set()
        result = []
        dirty = False
        for rel in names:
            full = folder_paths.get_full_path("loras", rel)
            if not full:
                continue
            live.add(rel)
            st = os.stat(full)
            sig = (st.st_mtime, st.st_size)
            memo = _MEMO.get(rel)
            if memo is None or memo["sig"] != sig:
                memo = {"sig": sig, "entry": _entry(rel, full)}
                _MEMO[rel] = memo
                dirty = True
            result.append(memo["entry"])
        for gone in [k for k in _MEMO if k not in live]:
            del _MEMO[gone]
            dirty = True
        result.sort(key=lambda e: e["display"].lower())
        _ = dirty
        return result


def resolve(rel):
    """rel → 校验后的绝对路径；不在 loras 落点内一律 None（防穿越）。"""
    full = folder_paths.get_full_path("loras", rel)
    if not full or not os.path.isfile(full):
        return None
    return full


def entry_for(rel):
    """rel → 单个选择器条目（复用 list_loras 的 _MEMO 缓存；不在 loras 落点内回 None）。
    /cft/detail 按需取单条用，不必全量 list_loras。"""
    with _LOCK:
        memo = _MEMO.get(rel)
    if memo is None:
        full = resolve(rel)
        if not full:
            return None
        memo = {"sig": None, "entry": _entry(rel, full)}
        with _LOCK:
            _MEMO[rel] = memo
    return memo["entry"]


def preview_sources(rel):
    """某个 LoRA 的全部预览来源：(本地绝对路径列表, 远程 URL 列表)。"""
    with _LOCK:
        memo = _MEMO.get(rel)
    if memo is None:
        full = resolve(rel)
        if not full:
            return [], []
        memo = {"sig": None, "entry": _entry(rel, full)}
        with _LOCK:
            _MEMO[rel] = memo
    e = memo["entry"]
    return _local_previews(e["_trunk"]), e["_remote"]
