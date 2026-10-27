# -*- coding: utf-8 -*-
"""工作流迁移包：工作流本体 + 依赖配方 + 节点安装计划。

纯编解码；只读给定的工作流文件，不联网、不执行工作流、不写盘。
包内不保留本机路径、API Key、Cookie 或签名下载链；模型条目由 recipe 统一清洗。
"""
import base64
import binascii
import datetime
import json
import os
import re
from urllib.parse import urlsplit

import recipe as recipe_mod

SCHEMA_VERSION = 1
KIND = "cft-workflow-bundle"
MAX_INPUT_BYTES = 32 * 1024 * 1024
MAX_WORKFLOW_BYTES = 16 * 1024 * 1024
MAX_TITLE = 200
MAX_NOTES = 20
MAX_PACKS = 200
MAX_MISSING = 100
MAX_CLASSES = 100
MAX_REQUIREMENTS = 200
MAX_INSTALL_HINT = 1000
WORKFLOW_EXTS = (".json", ".png", ".webp")


def _text(value, limit=4000):
    s = str(value or "").replace("\x00", "").strip()
    return s[:limit]


def _filename(value, fallback=""):
    s = _text(value, 500).replace("\\", "/").rsplit("/", 1)[-1]
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", s).strip(" .")
    return s[:200] or fallback


def _url(value):
    s = _text(value, 2000)
    try:
        parsed = urlsplit(s)
    except ValueError:
        return ""
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ""
    if parsed.username or parsed.password:
        return ""
    return s


def _int(value, limit=0):
    try:
        number = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return max(0, min(limit or 10 ** 9, number))


def _date():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _requirements(raw):
    out = []
    for item in raw if isinstance(raw, list) else []:
        text = _text(item, 300)
        if text and text not in out:
            out.append(text)
        if len(out) >= MAX_REQUIREMENTS:
            break
    return out


def _node_plan(raw):
    raw = raw if isinstance(raw, dict) else {}
    missing = []
    for item in raw.get("missing") if isinstance(raw.get("missing"), list) else []:
        if not isinstance(item, dict):
            continue
        classes = []
        for cls in item.get("classes") if isinstance(item.get("classes"), list) else []:
            cls = _text(cls, 300)
            if cls and cls not in classes:
                classes.append(cls)
            if len(classes) >= MAX_CLASSES:
                break
        missing.append({
            "title": _text(item.get("title") or item.get("repo"), 300),
            "repo": _url(item.get("repo")),
            "classes": classes,
            "required_by": _int(item.get("required_by")),
            "requirements": _requirements(item.get("requirements")),
            "install_hint": _text(item.get("install_hint"), MAX_INSTALL_HINT),
        })
        if len(missing) >= MAX_MISSING:
            break
    packs = []
    for item in raw.get("packs") if isinstance(raw.get("packs"), list) else []:
        if not isinstance(item, dict):
            continue
        packs.append({
            "name": _text(item.get("name"), 200),
            "title": _text(item.get("title") or item.get("name"), 300),
            "repo": _url(item.get("repo")),
            "version": _text(item.get("version"), 100),
            "commit": _text(item.get("commit"), 40),
            "disabled": bool(item.get("disabled")),
            "requirements": _requirements(item.get("requirements")),
            "requirements_status": "declared" if item.get("requirements_status") == "declared" else "unknown",
        })
        if len(packs) >= MAX_PACKS:
            break
    return {"missing": missing, "packs": packs}


def node_plan_from_environment(environment):
    """节点环境 → 可分享计划；只保留来源与声明，不保留任何本机路径。"""
    env = environment if isinstance(environment, dict) else {}
    return _node_plan({"missing": env.get("missing_packs") or [],
                       "packs": env.get("packs") or []})


def _recipe(raw, source_file="", title=""):
    raw = raw if isinstance(raw, dict) else {}
    rec, warnings = recipe_mod.build_recipe(
        raw.get("models") if isinstance(raw.get("models"), list) else [],
        title=_text(raw.get("title") or title, MAX_TITLE),
        source={"file": source_file},
        kind="workflow",
        nodes=raw.get("nodes") if isinstance(raw.get("nodes"), list) else [],
        notes=raw.get("notes") if isinstance(raw.get("notes"), list) else [],
    )
    created = _text(raw.get("created_at"), 80)
    if created:
        rec["created_at"] = created
    return rec, warnings


def _workflow_file(raw, warnings):
    if not isinstance(raw, dict):
        return None
    name = _filename(raw.get("name"), "workflow.json")
    if os.path.splitext(name)[1].lower() not in WORKFLOW_EXTS:
        warnings.append("工作流文件类型不支持，已跳过（只接受 JSON / PNG / WebP）")
        return None
    text = raw.get("text")
    if isinstance(text, str) and text:
        size = len(text.encode("utf-8"))
        if size > MAX_WORKFLOW_BYTES:
            warnings.append("工作流文件超过 16MB，已跳过")
            return None
        if name.lower().endswith(".json"):
            try:
                json.loads(text)
            except (TypeError, ValueError):
                warnings.append("工作流 JSON 无法解析；仍可保存，但不保证 ComfyUI 能打开")
        return {"name": name, "text": text}
    data = raw.get("data")
    if isinstance(data, str) and data:
        try:
            decoded = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            warnings.append("工作流 base64 无效，已跳过")
            return None
        if not decoded:
            return None
        if len(decoded) > MAX_WORKFLOW_BYTES:
            warnings.append("工作流文件超过 16MB，已跳过")
            return None
        return {"name": name, "encoding": "base64",
                "data": base64.b64encode(decoded).decode("ascii")}
    return None


def read_workflow_file(path):
    """读取要打进迁移包的工作流；超限/不可读返回 (None, warning)，不抛。"""
    path = str(path or "").strip()
    ext = os.path.splitext(path)[1].lower()
    if not path or not os.path.isfile(path):
        return None, "工作流文件不存在，迁移包只包含依赖配方"
    if ext not in WORKFLOW_EXTS:
        return None, "工作流文件类型不支持，迁移包只包含依赖配方"
    name = _filename(path, "workflow" + ext)
    try:
        size = os.path.getsize(path)
        if size > MAX_WORKFLOW_BYTES:
            return None, "工作流文件超过 16MB，未打包本体"
        with open(path, "rb") as f:
            data = f.read(MAX_WORKFLOW_BYTES + 1)
    except OSError as e:
        return None, "工作流文件读取失败：%s" % str(e)[:120]
    if len(data) > MAX_WORKFLOW_BYTES:
        return None, "工作流文件超过 16MB，未打包本体"
    if ext == ".json":
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return None, "工作流 JSON 不是 UTF-8，未打包本体"
        return {"name": name, "text": text}, ""
    return {"name": name, "encoding": "base64",
            "data": base64.b64encode(data).decode("ascii")}, ""


def build_bundle(analysis, recipe, node_plan, workflow_file=None, title="",
                 source_url="", notes=None, warnings=None):
    analysis = analysis if isinstance(analysis, dict) else {}
    file_name = _filename(analysis.get("file"), "workflow")
    clean_recipe, recipe_warnings = _recipe(
        recipe, source_file=file_name, title=title or (os.path.splitext(file_name)[0] + " 迁移包"))
    bundle = {
        "schema_version": SCHEMA_VERSION,
        "kind": KIND,
        "title": _text(title or clean_recipe.get("title"), MAX_TITLE),
        "created_at": _date(),
        "source": {"file": file_name, "url": _url(source_url)},
        "workflow": {"file": file_name, "node_count": _int(analysis.get("node_count"))},
        "recipe": clean_recipe,
        "node_plan": _node_plan(node_plan),
        "notes": [_text(x, 500) for x in (notes if isinstance(notes, list) else [])
                  if _text(x, 500)][:MAX_NOTES],
    }
    if workflow_file:
        bundle["workflow_file"] = workflow_file
    all_warnings = list(warnings or []) + recipe_warnings
    return bundle, all_warnings


def to_json(bundle, indent=2):
    return json.dumps(bundle, ensure_ascii=False, indent=indent)


def filename_for(bundle):
    slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff_-]+", "-",
                  _text((bundle or {}).get("title"), 80)).strip("-")
    return "cft-workflow-" + (slug or "bundle") + ".cftbundle"


def parse_bundle(text):
    if not isinstance(text, str):
        return {"ok": False, "msg": "迁移包必须是文本"}
    if not text.strip():
        return {"ok": False, "msg": "迁移包内容为空"}
    if len(text.encode("utf-8")) > MAX_INPUT_BYTES:
        return {"ok": False, "msg": "迁移包超过 32MB，已拒绝"}
    raw = recipe_mod._json_block(text)
    if not raw:
        return {"ok": False, "msg": "没有找到迁移包 JSON"}
    try:
        data = json.loads(raw)
    except (TypeError, ValueError) as e:
        return {"ok": False, "msg": "迁移包 JSON 解析失败：%s" % str(e)[:160]}
    if not isinstance(data, dict):
        return {"ok": False, "msg": "迁移包必须是对象"}
    version = data.get("schema_version")
    if version not in (SCHEMA_VERSION, str(SCHEMA_VERSION)):
        return {"ok": False, "msg": "不支持的迁移包版本：%s" % version}
    if data.get("kind") != KIND:
        return {"ok": False, "msg": "不是 CFT 工作流迁移包"}
    warnings = []
    source = data.get("source") if isinstance(data.get("source"), dict) else {}
    workflow = data.get("workflow") if isinstance(data.get("workflow"), dict) else {}
    source_file = _filename(source.get("file") or workflow.get("file"), "workflow")
    clean_recipe, recipe_warnings = _recipe(data.get("recipe"), source_file=source_file,
                                            title=_text(data.get("title"), MAX_TITLE))
    warnings.extend(recipe_warnings)
    workflow_file = _workflow_file(data.get("workflow_file"), warnings)
    bundle = {
        "schema_version": SCHEMA_VERSION,
        "kind": KIND,
        "title": _text(data.get("title") or clean_recipe.get("title"), MAX_TITLE),
        "created_at": _text(data.get("created_at"), 80),
        "source": {"file": source_file, "url": _url(source.get("url"))},
        "workflow": {"file": source_file,
                     "node_count": _int(workflow.get("node_count"))},
        "recipe": clean_recipe,
        "node_plan": _node_plan(data.get("node_plan")),
        "notes": [_text(x, 500) for x in (data.get("notes") if isinstance(data.get("notes"), list) else [])
                  if _text(x, 500)][:MAX_NOTES],
    }
    if workflow_file:
        bundle["workflow_file"] = workflow_file
    if not workflow_file and not clean_recipe.get("models") and not clean_recipe.get("nodes") \
            and not bundle["node_plan"]["missing"]:
        return {"ok": False, "msg": "迁移包里没有工作流或依赖信息", "warnings": warnings}
    return {"ok": True, "bundle": bundle, "warnings": warnings}


def workflow_bytes(bundle):
    item = (bundle or {}).get("workflow_file")
    if not isinstance(item, dict):
        return None
    if isinstance(item.get("text"), str):
        return item["text"].encode("utf-8")
    data = item.get("data")
    if isinstance(data, str):
        try:
            return base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            return None
    return None
