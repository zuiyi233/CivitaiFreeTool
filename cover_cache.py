# -*- coding: utf-8 -*-
"""封面缓存的尺寸、令牌与磁盘健康规则。

本模块只放无状态规则，方便 webui、桥和测试共用：
- 角色尺寸固定为 64/256/512/1024，不再按窗口宽度/缩放/DPR 生成新档；
- 本机封面 URL 用不可逆 token，不把用户绝对路径带给页面；
- 磁盘缩略图读取前做 JPEG 头尾校验，坏文件删除后回源。
"""
import hashlib
import json
import os
import tempfile

ROLE_SIZES = {"micro": 64, "thumb": 256, "preview": 512, "large": 1024}
LADDER = (64, 256, 512, 1024)
DEFAULT_ROLE = "thumb"


def role_size(role=DEFAULT_ROLE, fallback=256):
    """角色 → 固定边长；未知角色退回 thumb 尺寸。"""
    name = str(role or DEFAULT_ROLE).strip().lower()
    return int(ROLE_SIZES.get(name, fallback))


def normalize_edge(value=256, role=None):
    """把旧调用方的任意 size 收敛到固定阶梯，向上取最近档。"""
    if role in ROLE_SIZES:
        return role_size(role)
    try:
        edge = int(value)
    except (TypeError, ValueError, OverflowError):
        edge = role_size()
    for size in LADDER:
        if edge <= size:
            return size
    return LADDER[-1]


def token_for(cover_path):
    """封面文件的稳定不可逆令牌：同一路径重启后仍得到同一个 URL。"""
    source = os.path.normcase(os.path.abspath(str(cover_path or "")))
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:32]


def valid_jpeg(raw):
    """只接受本模块自己写出的 JPEG：SOI + EOI 都在，避免把截断文件当缓存。"""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) < 4:
        return False
    return bytes(raw[:3]) == b"\xff\xd8\xff" and bytes(raw[-2:]) == b"\xff\xd9"


def registry_path(app_dir):
    return os.path.join(str(app_dir or ""), "cover_tokens.json")


def load_registry(path):
    """token -> {model, cover}；坏文件按空表处理，不阻塞封面加载。"""
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for key, value in data.items():
        if not isinstance(value, dict):
            continue
        cover = str(value.get("cover") or "")
        if not cover:
            continue
        out[str(key)] = {"model": str(value.get("model") or ""), "cover": cover}
    return out


def save_registry(path, registry):
    """原子写；只保存有效条目，避免 token 文件无限长。"""
    if not path:
        return False
    try:
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        clean = {str(k): {"model": str(v.get("model") or ""), "cover": str(v.get("cover") or "")}
                 for k, v in (registry or {}).items()
                 if isinstance(v, dict) and v.get("cover")}
        fd, tmp = tempfile.mkstemp(dir=parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(clean, fh, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return True
    except Exception:
        return False


def register(registry, model_path, cover_path):
    """登记一个封面并返回 (token, changed)。同一封面跨模型共享同一个 token。"""
    token = token_for(cover_path)
    entry = {"model": str(model_path or ""), "cover": str(cover_path or "")}
    if registry.get(token) != entry:
        registry[token] = entry
        return token, True
    return token, False


def register_file(registry, cover_path):
    """登记一个独立帧/细节图文件；已由模型封面登记过的 token 不被空 model 覆盖。"""
    token = token_for(cover_path)
    if token not in registry:
        registry[token] = {"model": "", "cover": str(cover_path or "")}
        return token, True
    return token, False


def cache_manifest_entry(path, edge, raw, source_mtime_ns=0, source_size=0):
    """给可选 manifest/诊断用；当前缓存文件仍以内容签名为准，不依赖这份元数据。"""
    return {
        "path": str(path or ""),
        "edge": int(edge or 0),
        "bytes": len(raw or b""),
        "source_mtime_ns": int(source_mtime_ns or 0),
        "source_size": int(source_size or 0),
        "sha256": hashlib.sha256(bytes(raw or b"")).hexdigest()[:32],
    }
