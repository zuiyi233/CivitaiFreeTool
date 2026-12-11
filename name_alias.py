# -*- coding: utf-8 -*-
"""模型名称对照：工作流英文引用 ⇄ 本地文件名 ⇄ 中文显示名。

同一个模型在系统里有三种名字：
  1. 工作流 / 分享包里的引用名（作者机器上的文件名，通常是英文）；
  2. 本地磁盘上的文件名（用户可能用「文件名翻译为中文」改过、或下载时直接选了中文名）；
  3. 侧车里的 C 站英文名（`.civitai.info` 的 name）与中文译名。
只按「当前文件名」匹配时，1 与 2 一旦不同，导入的工作流就会报「找不到模型 / 找不到节点」。
本模块把三者收敛成一张可逆对照表，落在模型旁的 `<主干>.cft.json` 侧车里：
  · 改名时记录旧名（英文原名、旧主干）；
  · 翻译时记录中文名（`name_zh`）与英文原名（`source_name`）；
  · ComfyUI 插件与桌面端只读这个侧车，不依赖对方在线。

边界：只写 CFT 自有的 `.cft.json`，绝不改 `.civitai.info` 原文；
中文名只是显示层，英文原文、本地文件名、工作流里的引用值始终保留。
"""

import json
import os
import re
import tempfile
import time
import unicodedata

SIDECAR_SUFFIX = ".cft.json"
SIDECAR_VERSION = 1
MAX_ALIASES = 32
MAX_TEXT = 240

_WEIGHT_EXTS = (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".onnx", ".sft")
# 量化 / 剪枝后缀不是身份：`x_fp8.safetensors` 与 `x.safetensors` 指同一个模型。
_QUANT_NOISE = re.compile(r"(?i)(?:[-_. ](?:fp16|fp32|fp8|bf16|int8|int4|pruned|noema|ema))+$")
_SEPARATORS = re.compile(r"[_\-]+")
_CJK = re.compile(r"[\u3400-\u9fff]")
_read_cache = {}


def _text(value):
    return unicodedata.normalize("NFC", str(value or "")).strip()[:MAX_TEXT]


def basename(value):
    """引用里的文件名：去路径、去 URL 前缀，保留扩展名。"""
    text = _text(value).replace("\\", "/")
    if "://" in text:
        text = text.rsplit("/", 1)[-1]
    return text.rsplit("/", 1)[-1]


def stem(value):
    """文件名去权重扩展名；不是已知权重扩展名时退回 os.path.splitext。"""
    name = basename(value)
    low = name.casefold()
    for ext in _WEIGHT_EXTS:
        if low.endswith(ext):
            return name[:-len(ext)]
    return os.path.splitext(name)[0] or name


def has_cjk(value):
    return bool(_CJK.search(str(value or "")))


def norm_key(value):
    """别名归一化键：去路径/扩展名/量化后缀，分隔符统一成空格，大小写不敏感。

    只在精确文件名匹配失败后作为兜底使用；命中的前提是唯一，多个候选一律报歧义。
    """
    text = stem(value)
    text = _QUANT_NOISE.sub("", text)
    text = _SEPARATORS.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip().casefold()[:MAX_TEXT]


def sidecar_path(model_path):
    return os.path.splitext(str(model_path or ""))[0] + SIDECAR_SUFFIX


def read_sidecar(model_path):
    """读 `<主干>.cft.json`；缺失/损坏一律返回空字典。按 (path, mtime, size) 缓存。"""
    path = sidecar_path(model_path)
    try:
        st = os.stat(path)
    except OSError:
        return {}
    key = (path, st.st_mtime_ns, st.st_size)
    cached = _read_cache.get(path)
    if cached and cached[0] == key:
        return dict(cached[1])
    data = {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            data = loaded
    except (OSError, ValueError):
        data = {}
    _read_cache[path] = (key, data)
    return dict(data)


def sidecar_stats(directory):
    """一次 scandir 收集目录内所有 `.cft.json`：{主干: (mtime_ns, size)}。

    扫描主循环按目录批量取对照侧车的签名，避免每个模型一次 stat；
    侧车不存在时整目录零探测。Windows 下主干按大小写不敏感匹配。
    """
    out = {}
    fold = os.name == "nt"
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                name = entry.name
                if not name.endswith(SIDECAR_SUFFIX):
                    continue
                try:
                    st = entry.stat()
                except OSError:
                    continue
                stem = name[:-len(SIDECAR_SUFFIX)]
                out[stem.casefold() if fold else stem] = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    return out


def sidecar_stat_in(stats, model_path):
    """在 `sidecar_stats` 的结果里查一个模型的侧车签名；缺失返回 (0, 0)。"""
    stem = os.path.splitext(basename(model_path))[0]
    return (stats or {}).get(stem.casefold() if os.name == "nt" else stem) or (0, 0)

def write_sidecar(model_path, data):
    """把对照数据原子写回 `<主干>.cft.json`；目录不可写时返回 False，不抛异常。"""
    path = sidecar_path(model_path)
    payload = {
        "version": SIDECAR_VERSION,
        "source_name": _text(data.get("source_name"))[:MAX_TEXT],
        "name_zh": _text(data.get("name_zh"))[:MAX_TEXT],
        "aliases": [_text(x) for x in (data.get("aliases") or []) if _text(x)][:MAX_ALIASES],
        "updated_at": int(time.time()),
    }
    if not payload["source_name"]:
        payload.pop("source_name")
    if not payload["name_zh"]:
        payload.pop("name_zh")
    if not payload["aliases"]:
        payload.pop("aliases")
    try:
        folder = os.path.dirname(path)
        if not os.path.isdir(folder):
            return False
        fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    except OSError:
        return False
    _read_cache.pop(path, None)
    return True


def _merge_aliases(existing, additions):
    out = []
    seen = set()
    for value in list(existing or []) + list(additions or []):
        text = _text(value)
        key = text.casefold()
        if not text or key in seen:
            continue
        seen.add(key)
        out.append(text)
        if len(out) >= MAX_ALIASES:
            break
    return out


def record_rename(old_path, new_path, name_zh=None):
    """模型改名/移动成功后调用：把旧文件名、旧主干记进新文件的对照侧车。

    只记录「名字确实变了」的改名；纯移动（basename 不变）只沿用现有侧车。
    """
    if not new_path or not os.path.isfile(new_path):
        return read_sidecar(new_path)
    data = read_sidecar(new_path)
    old_name = basename(old_path)
    old_stem = stem(old_path)
    if old_name and old_name != basename(new_path):
        data["aliases"] = _merge_aliases(data.get("aliases"), [old_name, old_stem])
    if name_zh:
        data["name_zh"] = _text(name_zh)
        if not data.get("source_name") and old_stem and old_stem != name_zh:
            data["source_name"] = old_stem
    elif not data.get("name_zh"):
        # 「文件名翻译为中文」把文件直接改成中文名时，中文名就是新主干。
        new_stem = stem(new_path)
        if has_cjk(new_stem):
            data["name_zh"] = new_stem
            if not data.get("source_name") and old_stem and old_stem != new_stem:
                data["source_name"] = old_stem
    if data.get("aliases") or data.get("name_zh"):
        write_sidecar(new_path, data)
    return data


def record_translation(model_path, source, target):
    """记录一次「英文名 → 中文名」翻译（不改文件名）。"""
    if not model_path or not os.path.isfile(model_path):
        return {}
    data = read_sidecar(model_path)
    data["name_zh"] = _text(target)
    if source and not data.get("source_name"):
        data["source_name"] = _text(source)
    data["aliases"] = _merge_aliases(data.get("aliases"), [source])
    write_sidecar(model_path, data)
    return data


def _sidecar_entries(model_path):
    """从一个模型的侧车收集 (别名文本, 来源标签)。来源标签用于 UI 说明命中原因。"""
    data = read_sidecar(model_path)
    out = []
    if data.get("source_name"):
        out.append((data["source_name"], "translation"))
    if data.get("name_zh"):
        out.append((data["name_zh"], "translation"))
    for value in data.get("aliases") or []:
        out.append((value, "rename"))
    return out


def row_alias_items(row, extra_rows=None):
    """扫描行 → [{key, text, via}]：当前文件名、C 站名、原始下载名、改名旧名、中文译名。"""
    if not isinstance(row, dict):
        return []
    path = _text(row.get("path"))
    info = row.get("info") if isinstance(row.get("info"), dict) else {}
    out = []
    seen = set()

    def add(value, via):
        key = norm_key(value)
        if not key or key in seen:
            return
        seen.add(key)
        out.append({"key": key, "text": _text(value), "via": via})

    add(basename(path) or row.get("name"), "file")
    add(info.get("name") or row.get("civitai_name"), "civitai")
    model_meta = info.get("model") if isinstance(info.get("model"), dict) else {}
    add(model_meta.get("name"), "civitai")
    files = info.get("files")
    if isinstance(files, list):
        for item in files:
            if isinstance(item, dict):
                add(item.get("name"), "original")
    for text, via in _sidecar_entries(path):
        add(text, via)
    return out


def row_name_zh(row):
    """扫描行的中文显示名：`.cft.json` 优先，其次行字段；没有就空串。"""
    if not isinstance(row, dict):
        return ""
    data = read_sidecar(row.get("path"))
    return _text(data.get("name_zh") or row.get("name_zh"))


def build_alias_map(rows):
    """独立使用的轻量对照索引：{by_key: {key: [entry]}, entries: [...]}。

    桌面端的工作流匹配走 model_deps 的 by_alias（同一套数据、少一次去重），
    这里留给不需要完整模型索引的调用方（AI 工具、脚本、测试）。
    """
    by_key = {}
    entries = []
    seen_paths = set()
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        path = _text(row.get("path"))
        if not path or path.casefold() in seen_paths:
            continue
        seen_paths.add(path.casefold())
        entry = {"path": path, "name": basename(path), "name_zh": row_name_zh(row), "via": {}}
        for item in row_alias_items(row):
            by_key.setdefault(item["key"], []).append(entry)
            entry["via"][item["key"]] = item["via"]
        entries.append(entry)
    return {"by_key": by_key, "entries": entries}


def lookup(alias_map, name):
    """引用名 → [(entry, via)]，按路径去重。"""
    key = norm_key(name)
    if not key:
        return []
    out = []
    seen = set()
    for entry in (alias_map or {}).get("by_key", {}).get(key) or []:
        path = entry.get("path") or ""
        if path.casefold() in seen:
            continue
        seen.add(path.casefold())
        out.append((entry, (entry.get("via") or {}).get(key) or "alias"))
    return out
