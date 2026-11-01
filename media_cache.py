# -*- coding: utf-8 -*-
"""媒体缓存只读计划：孤儿海报与无主 `.images` 目录。

只读：不创建目录、不移动或删除文件；海报只按既有键规则比对，不读图片内容。

示例媒体摊平（2026-10-29 决策）后，帧文件与权重同目录（`<主干>_image_NN.jpg`）。它们**不进**
本模块的孤儿清单：回收入口是按这里的结果授权的，而帧与权重的对应关系会因为改名/归档/搬家短暂
断开，误删示例媒体不可恢复。历史 `<主干>.images/` 目录照旧继续找（存量不迁移），但「有主」的
判据补上新形状能给的那两点证据（同名权重本体、同主干的摊平帧），免得把同一个 bundle 劈成半份。
"""
import os

import example_media
import media_library
import storage_report
from comfy_metadata import WEIGHT_SUFFIXES

MAX_IMAGES_DIRS = 20000
MAX_SIZED_DIRS = 200
MAX_PLAN_ITEMS = 500
# 权重扩展名（comfy_metadata 唯一事实源）：历史 `.images` 目录的「有主」判定要认同名权重本体。
_WEIGHT_EXTS = tuple(sorted(set(WEIGHT_SUFFIXES)))


def _is_reparse(path):
    return storage_report._is_reparse(path)


def _poster_key(path):
    return os.path.splitext(os.path.basename(media_library.poster_path(path)))[0].casefold()


def orphan_posters(poster_dir, valid_paths, missing_paths):
    """对比媒体行键：无对应行的海报可回收；缺失行的海报先保留并单列。"""
    out = {"posters": [], "retained_missing": [], "warnings": [], "scanned": 0,
           "truncated": False}
    if not poster_dir:
        return out
    target = os.path.abspath(poster_dir)
    if not os.path.isdir(target):
        out["warnings"].append("海报缓存目录不存在")
        return out
    if _is_reparse(target):
        out["warnings"].append("海报缓存目录是符号链接或 junction，已跳过")
        return out
    known_valid = {_poster_key(path) for path in valid_paths or [] if str(path or "").strip()}
    known_missing = {_poster_key(path) for path in missing_paths or [] if str(path or "").strip()}
    try:
        names = sorted(os.listdir(target))
    except OSError as e:
        out["warnings"].append("海报缓存目录读取失败：%s" % type(e).__name__)
        return out
    for name in names:
        if out["scanned"] >= 200000:
            out["truncated"] = True
            out["warnings"].append("海报缓存达到扫描上限，结果已截断")
            break
        full = os.path.join(target, name)
        try:
            if _is_reparse(full) or not os.path.isfile(full):
                continue
        except OSError:
            continue
        if not name.casefold().endswith(".jpg"):
            out["warnings"].append("忽略非海报文件：%s" % name[:120])
            continue
        out["scanned"] += 1
        key = os.path.splitext(name)[0].casefold()
        if key in known_valid or key in known_missing:
            if key in known_missing:
                out["retained_missing"].append({"name": name, "path": full})
            continue
        try:
            size = int(os.path.getsize(full))
        except OSError:
            size = 0
        out["posters"].append({"name": name, "path": full, "size": size})
    return out


def _legacy_dir_owner_ok(base_real, wanted, frame_stems):
    """历史 `<主干>.images/` 目录有没有主人：同名的媒体/权重本体在，或同主干的摊平帧在。

    权重本体也算主人是新形状带来的必要证据：模型根被加进媒体根时（用户真这么配过），
    只按图片/视频扩展名找同名的话，一个**活着**的模型的 `<主干>.images/` 会被判成孤儿并
    进回收清单——那等于让用户一键删掉自己模型的首帧与原片。
    `frame_stems` 同理：`<主干>_image_01.jpg` 还在就说明这套示例媒体整体还在，只搬走一半会
    把「image_NN ↔ video_NN 同序号即同一帧」的对应关系劈断。"""
    name = os.path.basename(base_real).casefold()
    if not name:
        return False
    if name in frame_stems:
        return True
    if any(os.path.isfile(base_real + ext) for ext in wanted):
        return True
    return any(os.path.isfile(base_real + ext) for ext in _WEIGHT_EXTS)


def orphan_images_dirs(roots, exts, max_dirs=MAX_IMAGES_DIRS, max_sized=MAX_SIZED_DIRS):
    """在媒体根下找 `<名>.images/`，同目录没有任何同名媒体文件时列为孤儿。

    只报**目录**：摊平后的示例帧是散在模型目录里的文件，一条都不进这里（见模块文档）。"""
    out = {"dirs": [], "warnings": [], "scanned": 0, "truncated": False}
    wanted = {str(ext).casefold() for ext in exts or [] if str(ext).strip()}
    if not wanted:
        return out
    try:
        max_dirs = max(1, int(max_dirs))
        max_sized = max(0, int(max_sized))
    except (TypeError, ValueError, OverflowError):
        max_dirs, max_sized = MAX_IMAGES_DIRS, MAX_SIZED_DIRS
    for root in roots or []:
        text = str(root or "").strip()
        if not text:
            continue
        target = os.path.abspath(text)
        if not os.path.isdir(target):
            out["warnings"].append("媒体目录不存在：%s" % target)
            continue
        if _is_reparse(target):
            out["warnings"].append("媒体目录是符号链接或 junction，已跳过：%s" % target)
            continue
        try:
            for dirpath, dirnames, filenames in os.walk(target):
                if out["scanned"] >= max_dirs:
                    out["truncated"] = True
                    break
                # 摊平帧的主干（同目录一次算好，供历史目录的「有主」判定用）。
                # 只认示例媒体扩展名：`x_image_01.safetensors` 是真权重，名字撞了帧格式，
                # 不能替它的邻居 `x` 认领示例目录。
                frame_stems = set()
                for fn in filenames:
                    ext = os.path.splitext(fn)[1].lower()
                    if ext not in example_media.IMAGE_EXTS and ext not in example_media.VIDEO_EXTS:
                        continue
                    parsed = example_media.parse(fn)
                    if parsed:
                        frame_stems.add(parsed[0].casefold())
                keep = []
                for name in dirnames:
                    full = os.path.join(dirpath, name)
                    if _is_reparse(full):
                        continue
                    if not example_media.is_legacy_images_dir(name):
                        keep.append(name)
                        continue
                    base = full[:-len(example_media.LEGACY_DIR_SUFFIX)]
                    if _legacy_dir_owner_ok(base, wanted, frame_stems):
                        continue          # 有同名媒体，目录有主；也不进入它内部继续扫
                    usage = {"bytes": 0, "files": 0, "truncated": False}
                    if len(out["dirs"]) < max_sized:
                        usage = storage_report.walk_usage(full, max_seconds=1.0)
                    out["dirs"].append({
                        "name": name, "path": full, "size": int(usage.get("bytes") or 0),
                        "files": int(usage.get("files") or 0),
                        "truncated": bool(usage.get("truncated")),
                    })
                dirnames[:] = keep
                out["scanned"] += 1
                if out["truncated"]:
                    break
        except OSError as e:
            out["warnings"].append("媒体目录读取失败：%s" % type(e).__name__)
        if out["truncated"]:
            out["warnings"].append("媒体目录达到扫描上限，结果已截断")
            break
    return out


def allowed_items(plan):
    """计划 → {normcase abspath: kind}，供回收接口整批校验。"""
    return {key: kind for key, (kind, _path) in _index_plan(plan).items()}


def plan_paths(plan):
    """计划 → {normcase abspath: 计划里展示的原始路径}，用于回传结果。"""
    return {key: path for key, (_kind, path) in _index_plan(plan).items()}


def _index_plan(plan):
    items = {}
    for item in (plan.get("orphans", {}) or {}).get("posters", []) or []:
        path = str(item.get("path") or "").strip()
        if path:
            items[os.path.normcase(os.path.abspath(path))] = ("poster", path)
    for item in (plan.get("orphans", {}) or {}).get("images", []) or []:
        path = str(item.get("path") or "").strip()
        # 回收授权只发给历史 `<主干>.images/ **目录**：摊平后的帧是散在模型目录里的文件，
        # 万一上游（或旧版本前端）把某条帧塞进这份清单，这里不放行就永远删不到它。
        if not path or not example_media.is_legacy_images_dir(os.path.basename(path)):
            continue
        items[os.path.normcase(os.path.abspath(path))] = ("images", path)
    return items
