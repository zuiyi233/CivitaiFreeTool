# -*- coding: utf-8 -*-
"""模型库体检：只读扫描「缺封面 / 孤儿附属文件 / 失效封面索引 / 断链目录」。

判定复用桌面端已有的规则：封面用 model_manager.find_cover，附属文件用与下载归档一致的
命名（`.civitai.info` / `.info.json` / `_评论.txt` / `.example.json`），不另造一套。

本模块不删除任何东西：清理动作只返回「该删哪些索引项」，真正落盘由 webui 决定。
"""
import os

import example_media
import model_manager

SIDECAR_SUFFIXES = (".civitai.info", ".info.json", "_评论.txt", ".example.json")
COVER_SUFFIXES = (".preview.png", ".preview.jpg", ".preview.webp", ".preview.gif",
                  ".cover.png", ".cover.jpg", ".cover.jpeg", ".cover.webp")

CATEGORIES = ("missing_cover", "orphan_sidecar", "orphan_cover", "broken_root", "stale_cover_index")


def _strip_suffix(name, suffixes):
    low = name.lower()
    for suffix in suffixes:
        if low.endswith(suffix.lower()):
            return name[:len(name) - len(suffix)]
    return None


def _has_model_with_stem(directory, stem, names):
    for name in names:
        path = os.path.join(directory, name)
        head, ext = os.path.splitext(name)
        if head.lower() == stem.lower() and ext.lower() in model_manager.MODEL_EXTS and os.path.isfile(path):
            return True
    return False


def scan(model_paths, roots=(), cover_index=None):
    """返回体检报告。model_paths 来自扫描结果；roots 是配置里的模型目录。"""
    models = [os.path.abspath(p) for p in (model_paths or []) if p]
    missing_cover = []
    for path in models:
        if model_manager.find_cover(path):
            continue
        try:
            if example_media.collect(path, include_legacy=True):
                continue
        except OSError:
            pass
        missing_cover.append(path)

    orphan_sidecar, orphan_cover = [], []
    seen_dirs = set()
    for path in models:
        directory = os.path.dirname(path)
        if directory in seen_dirs:
            continue
        seen_dirs.add(directory)
        try:
            names = os.listdir(directory)
        except OSError:
            continue
        for name in names:
            full = os.path.join(directory, name)
            if not os.path.isfile(full):
                continue
            stem = _strip_suffix(name, SIDECAR_SUFFIXES)
            if stem is not None:
                if not _has_model_with_stem(directory, stem, names):
                    orphan_sidecar.append(full)
                continue
            stem = _strip_suffix(name, COVER_SUFFIXES)
            if stem is not None and not _has_model_with_stem(directory, stem, names):
                orphan_cover.append(full)

    broken_root = []
    for root in roots or ():
        value = str(root or "").strip()
        if value and not os.path.isdir(value):
            broken_root.append(value)

    stale_cover_index = []
    for model_path, cover_path in (cover_index or {}).items():
        if not cover_path or not os.path.isfile(str(cover_path)):
            stale_cover_index.append({"model": str(model_path), "cover": str(cover_path or "")})

    report = {
        "models": len(models),
        "missing_cover": sorted(missing_cover),
        "orphan_sidecar": sorted(orphan_sidecar),
        "orphan_cover": sorted(orphan_cover),
        "broken_root": sorted(broken_root),
        "stale_cover_index": sorted(stale_cover_index, key=lambda item: item["model"]),
    }
    report["counts"] = {key: len(report[key]) for key in CATEGORIES}
    report["counts"]["models"] = len(models)
    return report


def prune_cover_index(cover_index, report):
    """只保留仍然有效的索引项，返回 (新索引, 删掉的条数)。"""
    stale = {str(item["model"]) for item in (report.get("stale_cover_index") or [])}
    kept = {key: value for key, value in (cover_index or {}).items() if str(key) not in stale}
    return kept, len(cover_index or {}) - len(kept)
