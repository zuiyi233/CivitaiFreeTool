# -*- coding: utf-8 -*-
"""output 目录图片源：把「本次生成的图」也变成选择器可挑的一档。

为什么不让前端直接传绝对路径：output 目录里可能有别的东西，路径必须由服务端
自己拼并在 root 内校验（`..`、绝对路径、符号链接穿越一律拒绝）。

只读：列目录、算尺寸/时间；收藏入库仍走 `save_to_reference_impl` → 桌面端。
"""

import json
import os

import folder_paths

_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")
_MAX_FILES = 4000
_MAX_DEPTH = 4


def root():
    try:
        return folder_paths.get_output_directory()
    except Exception:
        return ""


def _is_image(name):
    return str(name).lower().endswith(_EXTS)


def _walk(root_dir):
    rows = []
    if not root_dir or not os.path.isdir(root_dir):
        return rows
    base_depth = root_dir.rstrip(os.sep).count(os.sep)
    for dirpath, dirnames, filenames in os.walk(root_dir):
        depth = dirpath.rstrip(os.sep).count(os.sep) - base_depth
        if depth >= _MAX_DEPTH:
            dirnames[:] = []
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if name.startswith(".") or not _is_image(name):
                continue
            full = os.path.join(dirpath, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            rel = os.path.relpath(full, root_dir).replace("\\", "/")
            rows.append({"rel": rel, "name": name, "size": st.st_size, "mtime": st.st_mtime})
            if len(rows) >= _MAX_FILES:
                return rows
    return rows


def list_images(q="", page=1, page_size=60, sort="time_desc"):
    """output 目录图片 → (总数, 当前页行, 是否被 _MAX_FILES 截断)。"""
    root_dir = root()
    rows = _walk(root_dir)
    capped = len(rows) >= _MAX_FILES
    needle = str(q or "").strip().lower()
    if needle:
        rows = [r for r in rows if needle in r["rel"].lower()]
    if sort == "time_asc":
        rows.sort(key=lambda r: r["mtime"])
    elif sort == "name_asc":
        rows.sort(key=lambda r: r["rel"].lower())
    elif sort == "size_desc":
        rows.sort(key=lambda r: r["size"], reverse=True)
    else:
        rows.sort(key=lambda r: r["mtime"], reverse=True)
    total = len(rows)
    page = max(1, int(page or 1))
    page_size = max(1, min(500, int(page_size or 60)))
    return total, rows[(page - 1) * page_size: page * page_size], capped


def resolve(rel):
    """相对名 → output 内的绝对路径；越界 / 不存在 / 非图片一律 None。"""
    rel = str(rel or "").strip().replace("\\", "/")
    if not rel or rel.startswith("/") or ".." in rel.split("/"):
        return None
    if not _is_image(rel):
        return None
    root_dir = root()
    if not root_dir:
        return None
    full = os.path.realpath(os.path.join(root_dir, rel))
    root_real = os.path.realpath(root_dir)
    if full != root_real and not full.startswith(root_real + os.sep):
        return None
    return full if os.path.isfile(full) else None


def _node_text(node, slot=None):
    """从文本编码节点里取提示词：CLIPTextEncode 用 text，Qwen 系用 prompt/negative_prompt。

    slot=1 是同一节点（如 TextEncodeQwenImage21）的负面输出口，只认 negative_prompt。"""
    inputs = node.get("inputs") if isinstance(node, dict) else None
    if not isinstance(inputs, dict):
        return ""
    if slot == 1 and isinstance(inputs.get("negative_prompt"), str):
        return inputs["negative_prompt"].strip()
    for key in ("text", "prompt", "negative_prompt"):
        val = inputs.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def _link_slot(link):
    return link[1] if isinstance(link, list) and len(link) > 1 else None


def _linked_node(graph, link):
    """[node_id, slot] → 目标节点 dict；不是链接/找不到回 None。"""
    if not isinstance(link, list) or not link:
        return None
    node = graph.get(str(link[0]))
    return node if isinstance(node, dict) else None


def _sampler_node(graph):
    for node in graph.values():
        if not isinstance(node, dict):
            continue
        ct = str(node.get("class_type") or "")
        if ct in ("KSampler", "KSamplerAdvanced", "SamplerCustom", "SamplerCustomAdvanced"):
            return node
    return None


def read_meta(rel):
    """output 图片的 PNG 文本块元数据：prompt/negative/loras/seed/steps/cfg/sampler/宽高。

    读不到（非 PNG / 无文本块 / 解析失败）回 {ok: False, msg}，不抛异常。"""
    full = resolve(rel)
    if not full:
        return {"ok": False, "msg": "output 文件不存在"}
    try:
        from PIL import Image
        with Image.open(full) as img:
            width, height = img.size
            text = dict(getattr(img, "text", None) or {})
    except Exception as e:
        return {"ok": False, "msg": "读取元数据失败：%s" % str(e)[:120]}
    out = {"ok": True, "width": width, "height": height, "prompt": "", "negative": "",
           "loras": [], "seed": None, "steps": None, "cfg": None, "sampler": ""}
    raw = text.get("prompt") or ""
    try:
        graph = json.loads(raw) if raw else None
    except ValueError:
        graph = None
    if not isinstance(graph, dict):
        return out
    for node in graph.values():
        if not isinstance(node, dict):
            continue
        ct = str(node.get("class_type") or "")
        if ct in ("LoraLoader", "LoraLoaderModelOnly"):
            inputs = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
            name = inputs.get("lora_name")
            if isinstance(name, str) and name.strip():
                weight = inputs.get("strength_model", inputs.get("strength_clip", 1.0))
                out["loras"].append({"name": name.strip(), "weight": weight})
    sampler = _sampler_node(graph)
    if sampler is not None:
        inputs = sampler.get("inputs") if isinstance(sampler.get("inputs"), dict) else {}
        pos_link, neg_link = inputs.get("positive"), inputs.get("negative")
        out["prompt"] = _node_text(_linked_node(graph, pos_link), _link_slot(pos_link))
        out["negative"] = _node_text(_linked_node(graph, neg_link), _link_slot(neg_link))
        seed = inputs.get("seed", inputs.get("noise_seed"))
        if isinstance(seed, (int, float)) and not isinstance(seed, bool):
            out["seed"] = int(seed)
        steps = inputs.get("steps")
        if isinstance(steps, (int, float)) and not isinstance(steps, bool):
            out["steps"] = int(steps)
        cfg = inputs.get("cfg")
        if isinstance(cfg, (int, float)) and not isinstance(cfg, bool):
            out["cfg"] = float(cfg)
        sampler_name = inputs.get("sampler_name")
        if not isinstance(sampler_name, str) or not sampler_name:
            linked = _linked_node(graph, inputs.get("sampler"))
            if isinstance(linked, dict):
                li = linked.get("inputs") if isinstance(linked.get("inputs"), dict) else {}
                sampler_name = li.get("sampler_name")
        if isinstance(sampler_name, str):
            out["sampler"] = sampler_name
    if not out["prompt"]:
        texts = []
        for node in graph.values():
            if not isinstance(node, dict):
                continue
            ct = str(node.get("class_type") or "")
            if "TextEncode" in ct or ct == "CLIPTextEncode":
                t = _node_text(node)
                if t:
                    texts.append(t)
        if texts:
            out["prompt"] = texts[0]
            if len(texts) > 1 and not out["negative"]:
                out["negative"] = texts[1]
    return out


def public_row(row):
    rel = row["rel"]
    return {
        "src": "output",
        "image_id": rel,
        "filename": row["name"],
        "label": rel,
        "collection": "output",
        "base_model": "",
        "ratio": "",
        "width": None,
        "height": None,
        "starred": 0,
        "has_meta": 0,
        "path": rel,          # 快照里存相对名，执行前由 resolve 换绝对路径
        "size": row["size"],
        "mtime": row["mtime"],
        "preview": "/cftimg/preview?src=output&id=" + _quote(rel),
    }


def _quote(value):
    from urllib.parse import quote
    return quote(str(value), safe="")
