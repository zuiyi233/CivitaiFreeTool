# -*- coding: utf-8 -*-
"""依赖配方：把工作流/资源引用的模型与节点固化成可分享 JSON/Markdown。

只保留 C 站 ID、文件名、类型、哈希与节点类名；不写本机绝对路径、密钥或 Cookie。
导入只做校验和归一化，不联网、不下载。
"""
import datetime
import json
import os
import re
from urllib.parse import urlsplit

import model_deps

SCHEMA_VERSION = 1
MAX_MODELS = 500
MAX_NODES = 500
MAX_NOTES = 100
MAX_TEXT = 4000
KINDS = {"workflow", "media", "refs", "update"}


def _text(value, limit=MAX_TEXT):
    s = str(value or "").replace("\x00", "").strip()
    return s[:limit]


def _filename(value):
    s = _text(value, 500).replace("\\", "/")
    return s.rsplit("/", 1)[-1]


def _id(value):
    s = str(value or "").strip()
    return s if s.isdigit() and int(s) > 0 and len(s) <= 20 else ""


def _hash(value):
    s = str(value or "").strip().upper()
    if 8 <= len(s) <= 128 and re.fullmatch(r"[0-9A-F]+", s):
        return s
    return ""


def _url(value):
    s = _text(value, 2000)
    try:
        p = urlsplit(s)
    except ValueError:
        return ""
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
        return ""
    return s


def _model(raw):
    if isinstance(raw, str):
        name = model_deps.ref_name(raw)
        mid = vid = ""
        file_ids, sha = [], ""
    elif isinstance(raw, dict):
        name = model_deps.ref_name(raw)
        mid, vid = model_deps.resource_ids(raw)
        mid, vid = _id(mid), _id(vid)
        file_ids = raw.get("file_ids") or raw.get("fileIds") or []
        if not isinstance(file_ids, list):
            file_ids = [file_ids]
        sha = _hash(raw.get("sha256") or raw.get("hash"))
        if not sha:
            hashes = raw.get("hashes")
            if isinstance(hashes, dict):
                sha = _hash(hashes.get("SHA256") or hashes.get("sha256"))
    else:
        return None
    name = _filename(name)
    if not name and not mid and not vid:
        return None
    ids = []
    for fid in file_ids if isinstance(file_ids, list) else []:
        fid = _id(fid)
        if fid and fid not in ids:
            ids.append(fid)
    out = {"name": name, "required": True}
    if isinstance(raw, dict):
        kind = _text(raw.get("type"), 80)
        base = _text(raw.get("baseModel") or raw.get("base_model") or raw.get("base"), 120)
        if kind:
            out["type"] = kind
        if base:
            out["base_model"] = base
        if raw.get("required") is False:
            out["required"] = False
    if mid:
        out["model_id"] = mid
    if vid:
        out["version_id"] = vid
    if ids:
        out["file_ids"] = ids[:20]
    if sha:
        out["sha256"] = sha
    return out


def _node(raw):
    if isinstance(raw, str):
        cls = _text(raw, 300)
        pack = {}
    elif isinstance(raw, dict):
        cls = _text(raw.get("class_type") or raw.get("type") or raw.get("name"), 300)
        raw_pack = raw.get("pack") if isinstance(raw.get("pack"), dict) else {}
        pack = {}
        title = _text(raw_pack.get("title"), 300)
        url = _url(raw_pack.get("url"))
        if title:
            pack["title"] = title
        if url:
            pack["url"] = url
    else:
        return None
    if not cls:
        return None
    out = {"class_type": cls}
    if pack:
        out["pack"] = pack
    return out


def _source(raw):
    if isinstance(raw, str):
        return {"file": _filename(raw)} if raw.strip() else {}
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key in ("file", "name", "kind"):
        value = _text(raw.get(key), 300)
        if value:
            out[key] = _filename(value) if key == "file" else value
    return out


def _dedup(items, key_fn):
    out, seen = [], set()
    for item in items:
        key = key_fn(item)
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def build_recipe(refs, title="", source=None, kind="refs", nodes=None, notes=None):
    models = []
    for raw in refs if isinstance(refs, list) else []:
        item = _model(raw)
        if item:
            models.append(item)
    models = _dedup(models, lambda x: (x.get("model_id") or "", x.get("version_id") or "",
                                       (x.get("name") or "").casefold()))
    node_items = []
    for raw in nodes if isinstance(nodes, list) else []:
        item = _node(raw)
        if item:
            node_items.append(item)
    node_items = _dedup(node_items, lambda x: x.get("class_type") or "")
    note_items = []
    for raw in notes if isinstance(notes, list) else []:
        item = _text(raw, 500)
        if item:
            note_items.append(item)
    safe_kind = kind if kind in KINDS else "refs"
    recipe = {
        "schema_version": SCHEMA_VERSION,
        "kind": safe_kind,
        "title": _text(title, 200) or "模型依赖配方",
        "created_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": _source(source),
        "models": models[:MAX_MODELS],
        "nodes": node_items[:MAX_NODES],
        "notes": note_items[:MAX_NOTES],
    }
    warnings = []
    if len(models) > MAX_MODELS:
        warnings.append("模型超过 %d 条，已截断" % MAX_MODELS)
    if len(node_items) > MAX_NODES:
        warnings.append("节点超过 %d 条，已截断" % MAX_NODES)
    return recipe, warnings


def to_refs(recipe):
    refs = []
    for m in (recipe or {}).get("models") or []:
        ref = {"name": m.get("name") or ""}
        if m.get("model_id"):
            ref["modelId"] = m["model_id"]
        if m.get("version_id"):
            ref["modelVersionId"] = m["version_id"]
        if m.get("type"):
            ref["type"] = m["type"]
        if m.get("base_model"):
            ref["baseModel"] = m["base_model"]
        if ref.get("name") or ref.get("modelId") or ref.get("modelVersionId"):
            refs.append(ref)
    return refs


def _json_block(text):
    raw = str(text or "").strip()
    if raw.startswith("{"):
        return raw
    matches = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.S | re.I)
    if matches:
        return max(matches, key=len)
    start, end = raw.find("{"), raw.rfind("}")
    return raw[start:end + 1] if start >= 0 and end > start else ""


def parse_recipe(text):
    raw = _json_block(text)
    if not raw:
        return {"ok": False, "msg": "没有找到 JSON 配方"}
    try:
        data = json.loads(raw)
    except Exception as e:
        return {"ok": False, "msg": "配方 JSON 解析失败: %s" % str(e)[:160]}
    if isinstance(data, dict) and isinstance(data.get("recipe"), dict):
        data = data["recipe"]
    if not isinstance(data, dict):
        return {"ok": False, "msg": "配方必须是对象"}
    version = data.get("schema_version")
    if version not in (SCHEMA_VERSION, str(SCHEMA_VERSION)):
        return {"ok": False, "msg": "不支持的配方版本：%s" % version}
    warnings = []
    models = []
    for raw_model in data.get("models") if isinstance(data.get("models"), list) else []:
        item = _model(raw_model)
        if item:
            models.append(item)
        else:
            warnings.append("忽略无效模型条目")
    models = _dedup(models, lambda x: (x.get("model_id") or "", x.get("version_id") or "",
                                       (x.get("name") or "").casefold()))[:MAX_MODELS]
    nodes = []
    for raw_node in data.get("nodes") if isinstance(data.get("nodes"), list) else []:
        item = _node(raw_node)
        if item:
            nodes.append(item)
        else:
            warnings.append("忽略无效节点条目")
    nodes = _dedup(nodes, lambda x: x.get("class_type") or "")[:MAX_NODES]
    notes = [_text(x, 500) for x in (data.get("notes") if isinstance(data.get("notes"), list) else []) if _text(x, 500)][:MAX_NOTES]
    recipe = {
        "schema_version": SCHEMA_VERSION,
        "kind": data.get("kind") if data.get("kind") in KINDS else "refs",
        "title": _text(data.get("title"), 200) or "模型依赖配方",
        "created_at": _text(data.get("created_at"), 80),
        "source": _source(data.get("source")),
        "models": models,
        "nodes": nodes,
        "notes": notes,
    }
    if not models and not nodes:
        return {"ok": False, "msg": "配方里没有可用的模型或节点", "warnings": warnings}
    return {"ok": True, "recipe": recipe, "refs": to_refs(recipe), "warnings": warnings}


def _md_cell(value):
    return _text(value, 1000).replace("|", "\\|").replace("\n", " ")


def to_markdown(recipe, warnings=None):
    recipe = recipe or {}
    lines = ["# " + _md_cell(recipe.get("title") or "模型依赖配方"), ""]
    if recipe.get("created_at"):
        lines.append("- 生成时间：" + _md_cell(recipe.get("created_at")))
    if (recipe.get("source") or {}).get("file"):
        lines.append("- 来源文件：" + _md_cell(recipe["source"]["file"]))
    lines.append("- 模型：" + str(len(recipe.get("models") or [])) + " 个")
    lines.append("- 节点：" + str(len(recipe.get("nodes") or [])) + " 个")
    lines.append("")
    lines.append("## 模型")
    lines.append("")
    lines.append("| 名称 | 类型 | 底模 | 模型 ID | 版本 ID | SHA256 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for m in recipe.get("models") or []:
        lines.append("| " + " | ".join([
            _md_cell(m.get("name")), _md_cell(m.get("type")), _md_cell(m.get("base_model")),
            _md_cell(m.get("model_id")), _md_cell(m.get("version_id")),
            _md_cell((m.get("sha256") or "")[:16]),
        ]) + " |")
    if not (recipe.get("models") or []):
        lines.append("| — | — | — | — | — | — |")
    lines.append("")
    lines.append("## 自定义节点")
    lines.append("")
    if recipe.get("nodes"):
        lines.append("| 节点类名 | 节点包 | 仓库 |")
        lines.append("| --- | --- | --- |")
        for n in recipe.get("nodes") or []:
            pack = n.get("pack") or {}
            lines.append("| " + " | ".join([
                _md_cell(n.get("class_type")), _md_cell(pack.get("title")), _md_cell(pack.get("url")),
            ]) + " |")
    else:
        lines.append("（未记录节点）")
    if warnings:
        lines += ["", "## 导入提示", ""] + ["- " + _md_cell(w) for w in warnings]
    lines += ["", "## 完整配方（可导入 CFT）", "", "```json",
              json.dumps(recipe, ensure_ascii=False, indent=2), "```", ""]
    return "\n".join(lines)


def filename_for(recipe, ext="json"):
    slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff_-]+", "-", _text((recipe or {}).get("title"), 80)).strip("-")
    return "cft-recipe-" + (slug or "dependencies") + "." + ("md" if ext == "md" else "json")
