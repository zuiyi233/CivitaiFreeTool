# -*- coding: utf-8 -*-
"""全类型模型体检：工作流里的 loader 引用 → 本地文件是否存在 / 能否按对照名找回。

与 LoRA 选择器共用同一套「对照名」口径：
  · 精确名：`folder_paths.get_filename_list(type)` 里就有（等价于 ComfyUI 自己认的名字）；
  · 对照名：模型旁 `<主干>.cft.json`（桌面端改名/翻译写入）里的旧文件名、C 站英文名、中文译名；
  · LoRA 额外复用 `scanner` 的富索引（还包含 `.civitai.info` 的模型名与原始下载名）。

边界：只读判断，不写侧车、不改工作流。唯一命中才算「可按对照名修复」；
多个候选显式报 ambiguous，绝不替用户猜。索引按类型缓存 `_TTL` 秒，侧车变更最多延迟一个 TTL。
"""

import json
import os
import threading
import time

import folder_paths

from . import scanner

_TTL = 60.0
_LOCK = threading.Lock()
_CACHE = {}            # type_name -> {"at": monotonic, "names": set, "alias": {key: set(rel)}}
_ALIAS_CACHE = {}      # sidecar path -> (mtime_ns, size, [alias strings])
SIDECAR = ".cft.json"
# 同一类模型在不同 ComfyUI 版本的目录名（新旧前端都认）：text_encoders ↔ clip、
# diffusion_models ↔ unet。工作流按自己的口径给类型，查索引时落到实际注册的目录名。
_TYPE_ALIASES = {
    "text_encoders": ("clip",),
    "clip": ("text_encoders",),
    "diffusion_models": ("unet",),
    "unet": ("diffusion_models",),
}
_WEIGHT_EXTS = (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".onnx", ".sft")
_MAX_ALIASES = 32

_alias_key = scanner._alias_key   # 同一口径：去路径/扩展名/量化后缀、分隔符归一、忽略大小写


def _sidecar_aliases(path):
    """读一个 `<主干>.cft.json` 里的对照名（旧文件名 / C 站名 / 中文名），按 mtime+size 缓存。"""
    try:
        st = os.stat(path)
    except OSError:
        return []
    key = (st.st_mtime_ns, st.st_size)
    cached = _ALIAS_CACHE.get(path)
    if cached and cached[0] == key[0] and cached[1] == key[1]:
        return cached[2]
    values = []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = None
    if isinstance(data, dict):
        for field in ("source_name", "name_zh"):
            text = str(data.get(field) or "").strip()
            if text:
                values.append(text)
        for item in (data.get("aliases") or [])[:_MAX_ALIASES]:
            text = str(item or "").strip()
            if text:
                values.append(text)
    _ALIAS_CACHE[path] = (key[0], key[1], values)
    return values


def _scan_sidecars(type_name, names):
    """遍历该类型的模型根目录，把侧车里的对照名映射回本地相对名。

    只认「侧车同目录、同主干」的权重文件，且本地相对名必须在 folder_paths 列表里，
    这样已被删除的模型不会留下幽灵映射。os.walk 每类每次检查只做一遍（结果进缓存）。"""
    try:
        roots = list(folder_paths.get_folder_paths(type_name))
    except Exception:
        return {}
    wanted = set(names)
    alias = {}
    for root in roots:
        try:
            walker = os.walk(root)
        except OSError:
            continue
        for dirpath, _dirnames, filenames in walker:
            sidecars = [fn for fn in filenames if fn.endswith(SIDECAR)]
            if not sidecars:
                continue
            files = set(filenames)
            for sidecar in sidecars:
                stem = sidecar[:-len(SIDECAR)]
                local = [fn for fn in files
                         if os.path.splitext(fn)[0] == stem and fn.lower().endswith(_WEIGHT_EXTS)]
                if not local:
                    continue
                rel_dir = os.path.relpath(dirpath, root).replace("\\", "/")
                rel_prefix = "" if rel_dir in (".", "") else rel_dir + "/"
                for filename in local:
                    rel = rel_prefix + filename
                    if rel not in wanted:
                        continue
                    for value in _sidecar_aliases(os.path.join(dirpath, sidecar)):
                        key = _alias_key(value)
                        if key:
                            alias.setdefault(key, set()).add(rel)
    return alias


def _index(type_name):
    """某类型的本地名集合 + 对照名索引；按类型缓存 `_TTL` 秒。"""
    now = time.monotonic()
    with _LOCK:
        cached = _CACHE.get(type_name)
        if cached and now - cached["at"] < _TTL:
            return cached
    names = set(folder_paths.get_filename_list(type_name))
    alias = {}
    for name in names:
        key = _alias_key(name)
        if key:
            alias.setdefault(key, set()).add(name)
    for key, values in _scan_sidecars(type_name, names).items():
        alias.setdefault(key, set()).update(values)
    entry = {"at": now, "names": names, "alias": alias}
    with _LOCK:
        _CACHE[type_name] = entry
    return entry


def _registered():
    try:
        return folder_paths.folder_names_and_paths
    except Exception:
        return {}


def actual_type(type_name):
    """请求的类型名 → 实际注册的 folder_paths 目录名（含新旧别名）；都不存在返回空串。"""
    registered = _registered()
    if type_name in registered:
        return type_name
    for alias in _TYPE_ALIASES.get(type_name, ()):
        if alias in registered:
            return alias
    return ""


def supported(type_name):
    return bool(actual_type(type_name))


def resolve(type_name, ref):
    """一个引用 → {"status": ok|alias|ambiguous|missing|unsupported|empty, ...}。"""
    type_name = str(type_name or "").strip()
    ref = str(ref or "").strip()
    if not ref:
        return {"status": "empty"}
    actual = actual_type(type_name)
    if not actual:
        return {"status": "unsupported"}
    try:
        index = _index(actual)
    except Exception as exc:
        return {"status": "unsupported", "msg": str(exc)[:160]}
    if ref in index["names"] or ref.replace("\\", "/") in index["names"]:
        return {"status": "ok"}
    try:
        if folder_paths.get_full_path(actual, ref):
            return {"status": "ok"}
    except Exception:
        pass
    hits = set(index["alias"].get(_alias_key(ref)) or ())
    if type_name == "loras":
        # 选择器的富索引更全（含 .civitai.info 的名字）：只补，不覆盖本地名集合
        hits.update(scanner.resolve_alias(ref))
    if len(hits) == 1:
        return {"status": "alias", "to": next(iter(hits))}
    if len(hits) > 1:
        return {"status": "ambiguous", "hits": sorted(hits)[:8]}
    return {"status": "missing"}


def resolve_many(refs):
    """批量：refs = [{type, name}] → 同序结果（附带原 ref 字段，方便前端对回工作流控件）。"""
    out = []
    for ref in refs or []:
        if not isinstance(ref, dict):
            continue
        result = {"type": str(ref.get("type") or ""), "name": str(ref.get("name") or "")}
        result.update(resolve(result["type"], result["name"]))
        out.append(result)
    return out
