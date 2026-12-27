# -*- coding: utf-8 -*-
"""模型归档：把权重与已知侧车移到独立归档根，保留可核对清单与恢复能力。

只移动、不改名、不覆盖、不删除；计划只读，执行需调用方先拿到用户确认。

示例媒体摊平（2026-10-29 用户决策）之后，帧文件与权重同目录（`<主干>_image_NN.jpg` /
`<主干>_video_NN.mp4`），归档必须把它们当同一个 bundle 一起搬走——只搬权重等于把示例图
丢在原地变成孤儿。历史形状 `<主干>.images/` 目录**不迁移**，所以读侧继续认它、一起搬走。
"""
import json
import os
import re
import shutil
import time

import example_media
import model_manager

MANIFEST_VERSION = 1
MAX_PLAN_ITEMS = 200
MAX_MANIFEST_ITEMS = 5000
MAX_SIDECARS = 80
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_SIDE_SUFFIXES = tuple(model_manager._SIDE_EXTS) + (example_media.LEGACY_DIR_SUFFIX,)


def _text(value, limit=4000):
    return str(value or "").replace("\x00", "")[:limit]


def _norm(path):
    return os.path.normcase(os.path.abspath(str(path or "")))


def _within(root, path):
    return path == root or path.startswith(root + os.sep)


def _is_reparse(path):
    try:
        if os.path.islink(path):
            return True
        st = os.stat(path, follow_symlinks=False)
    except (OSError, ValueError):
        return False
    return bool(getattr(st, "st_file_attributes", 0) & 0x400)


def _is_weight(path):
    return os.path.splitext(str(path or ""))[1].lower() in model_manager.MODEL_EXTS


def _label(name):
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name or "")).strip(" .")
    return text or "root"


def dir_state(value, roots, forbidden=(), check_write=False):
    """归档目录校验；原因为空表示可用（空路径=尚未设置）。"""
    text = str(value or "").strip()
    if not text:
        return {"dir": "", "valid": False, "reason": "尚未设置归档目录"}
    target = os.path.abspath(os.path.expanduser(text))
    if not os.path.isdir(target):
        return {"dir": target, "valid": False, "reason": "归档目录不存在"}
    if _is_reparse(target):
        return {"dir": target, "valid": False, "reason": "归档目录是符号链接或 junction"}
    real = _norm(target)
    for root in roots or []:
        if _within(_norm(root), real):
            return {"dir": target, "valid": False,
                    "reason": "归档目录不能位于模型根之内（%s）" % os.path.basename(str(root))}
    for item in forbidden or []:
        if str(item or "").strip() and _within(_norm(item), real):
            return {"dir": target, "valid": False, "reason": "归档目录不能是源码或应用数据目录"}
    if check_write and not os.access(target, os.W_OK):
        return {"dir": target, "valid": False, "reason": "归档目录不可写"}
    return {"dir": target, "valid": True, "reason": ""}


def _root_labels(roots):
    labels, used = {}, set()
    for index, root in enumerate(roots or []):
        base = _label(os.path.basename(str(root).rstrip("\\/")))
        name, n = base, 2
        while name.casefold() in used:
            name = "%s-%d" % (base, n)
            n += 1
        used.add(name.casefold())
        labels[_norm(root)] = name
    return labels


def frame_suffixes(model_path):
    """摊平形状：权重同目录里属于它的示例帧，返回 [(绝对路径, 「主干之后那一段」)]。

    清单历史上只存「后缀字符串」，恢复时按 `<归档主干>+后缀` 反推路径；摊平的帧同样以主干开头、
    同样与权重同目录，所以 `_image_01.jpg` 这种「主干之后的尾巴」正好能沿用这套机制，不必给
    清单加新字段（旧清单因此仍然可读，新清单在旧代码里也只是少几条附属，不会误删）。

    这里刻意不用 `example_media.collect()`：collect 会把重解析点条目**静默跳过**，而归档必须
    「宁可拒绝整批也不悄悄漏掉一个文件」——链接帧交给 `_check_sidecar` 判成拒绝。
    也刻意不收权重扩展名的文件：`<主干>_image_01.safetensors` 这种名字撞了帧格式的**真权重**
    有自己的归档记录，把它当附属搬走等于替别人做了决定。"""
    p = str(model_path or "")
    stem = example_media.stem_of(p)
    if not stem:
        return []
    folder = os.path.dirname(os.path.abspath(p)) or "."
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    out = []
    for name in names:
        if not example_media.is_frame_of(name, stem):
            continue
        full = os.path.join(folder, name)
        if _is_weight(full):
            continue
        # 只认示例媒体扩展名：`a_image_01.exe` 这种怪值不是帧，收进清单后 `manifest_suffix_ok`
        # 又把它丢掉，结果就是「文件搬走了、清单忘了」——半个 bundle 都恢复不了。
        ext = os.path.splitext(name)[1].lower()
        if ext not in example_media.IMAGE_EXTS and ext not in example_media.VIDEO_EXTS:
            continue
        out.append((full, name[len(stem):]))
    return out


def _folder_weight_stems(model_path):
    """权重所在目录里的权重主干集合（小写）——判断一帧示例媒体归谁用。"""
    folder = os.path.dirname(os.path.abspath(str(model_path or ""))) or "."
    try:
        names = os.listdir(folder)
    except OSError:
        return set()
    return {os.path.splitext(n)[0].casefold() for n in names if _is_weight(os.path.join(folder, n))}


def sidecar_sources(model_path):
    base = os.path.splitext(str(model_path))[0]
    stem = example_media.stem_of(model_path)
    weight_stems = _folder_weight_stems(model_path)
    out = []
    for suffix in _SIDE_SUFFIXES:
        candidate = base + suffix
        if not os.path.lexists(candidate):
            continue
        # `_SIDE_EXTS` 里含全部图片扩展名（历史上那是 find_cover 的具名封面 `<主干>.jpg`）。摊平之后
        # 这个名字会撞上别人的帧：权重 `x_image_01.safetensors` 的「同名图片」`x_image_01.jpg`
        # 其实归 `x.safetensors`，照着后缀表搬走就是偷别人的示例媒体。
        # 判据要收窄到三条同时成立：媒体扩展名 + 认得出帧命名 + 那个主干在本目录**真有**权重。
        # 少一条都会误伤：`.json`/`.txt` 侧车与 `<主干>.images` 目录必须照搬，本目录没有 `x` 权重时
        # `x_image_01.jpg` 也只能当成 `x_image_01` 自己的封面。
        name = os.path.basename(candidate)
        if (suffix in example_media.IMAGE_EXTS or suffix in example_media.VIDEO_EXTS):
            parsed = example_media.parse(name)
            if parsed and parsed[0] != stem and parsed[0].casefold() in weight_stems:
                continue
        out.append({"path": candidate, "suffix": suffix})
    for path, suffix in frame_suffixes(model_path):
        out.append({"path": path, "suffix": suffix})
    # 社区 Gallery 产物（`<主干>_gallery.json` / `<主干>_gallery_NNN.*`）也随模型归档。
    import gallery_archive
    for path, suffix in gallery_archive.collect_sidecars(model_path):
        out.append({"path": path, "suffix": suffix})
    return out


def manifest_suffix_ok(text):
    """清单里的附属名是否仍可用于恢复：固定后缀表 + 摊平帧的尾巴（`_image_01.jpg`）+ Gallery 产物。"""
    if not text:
        return False
    if text in _SIDE_SUFFIXES:
        return True
    import gallery_archive
    if gallery_archive.is_gallery_suffix(text):
        return True
    # 帧的尾巴一定以 `_` 开头（`<主干>` 之后那一段）；不带 `_` 前缀的整名（`a_image_01.jpg`）
    # 会被主干规则误认成尾巴，恢复时拼出 `a` + `a_image_01.jpg` 这种谁也不属于的路径。
    if not text.startswith("_"):
        return False
    # 只认「真的带媒体扩展名」的帧尾巴：`parse` 只看主干，扩展名这里自己把一道，
    # 清单里的怪值（`_video_99.exe`）就不会把恢复路径指向一个谁也没写过的文件。
    ext = os.path.splitext(text)[1].lower()
    if ext not in example_media.IMAGE_EXTS and ext not in example_media.VIDEO_EXTS:
        return False
    return bool(example_media.parse("cft-probe" + text))


def _hash_for(path, size, mtime_ns, hashes):
    entry = (hashes or {}).get(_norm(path))
    if not isinstance(entry, dict):
        return "", "unknown"
    sha = str(entry.get("sha256") or "").strip().lower()
    try:
        same = (int(entry.get("size") or -1) == size
                and int(entry.get("mtime") or -1) == mtime_ns)
    except (TypeError, ValueError):
        same = False
    if sha and _SHA_RE.fullmatch(sha) and same:
        return sha, "known"
    return "", "unknown"


def _check_sidecar(src):
    if _is_reparse(src):
        return "附属文件是符号链接或 junction"
    if example_media.is_legacy_images_dir(src):
        return "" if os.path.isdir(src) else "图片缓存不是目录"
    return "" if os.path.isfile(src) else "附属文件不存在或不是普通文件"


def plan(paths, rows, roots, archive_dir, active_paths=None, manifest=None,
         hashes=None, forbidden=()):
    """只读计划：返回可归档项与逐项拒绝原因；不创建目录、不写盘。"""
    state = dir_state(archive_dir, roots, forbidden)
    roots = [str(root) for root in roots or [] if str(root or "").strip()]
    roots_norm = [_norm(root) for root in roots]
    labels = _root_labels(roots)
    rows_by_key = {}
    for row in rows or []:
        path = str((row or {}).get("path") or "")
        if path:
            rows_by_key[_norm(path)] = row
    archived_keys = set()
    for entry in (manifest or {}).get("items") or []:
        if isinstance(entry, dict) and entry.get("path"):
            archived_keys.add(_norm(entry["path"]))
    active = set(active_paths or [])

    items, rejected, targets = [], [], set()
    for raw in paths or []:
        text = str(raw or "").strip()
        if not text:
            continue
        real = _norm(text)
        abs_src = os.path.abspath(text)
        if any(item["_key"] == real for item in items) or any(
                item["path"] and _norm(item["path"]) == real for item in rejected):
            continue
        reason = ""
        if not state["valid"]:
            reason = state["reason"]
        elif not any(_within(root, real) for root in roots_norm):
            reason = "路径不在模型根内"
        elif not os.path.isfile(abs_src):
            reason = "文件不存在或不是普通文件"
        elif _is_reparse(abs_src):
            reason = "文件是符号链接或 junction"
        elif not _is_weight(abs_src):
            reason = "不是模型权重文件"
        elif real in active:
            reason = "文件正在下载中"
        elif real in archived_keys:
            reason = "该模型已在归档清单中"
        if reason:
            rejected.append({"path": text, "reason": reason})
            continue
        root = next(root for root in roots if _within(_norm(root), real))
        root_abs = os.path.abspath(root)
        rel = os.path.relpath(abs_src, root_abs)
        target = os.path.join(state["dir"], labels[_norm(root)], rel)
        target_norm = _norm(target)
        if target_norm in targets:
            rejected.append({"path": text, "reason": "本批目标路径重复"})
            continue
        try:
            st = os.stat(abs_src)
        except OSError:
            rejected.append({"path": text, "reason": "无法读取文件状态"})
            continue
        sidecars, side_reason = [], ""
        base_dst = os.path.splitext(target)[0]
        for side in sidecar_sources(abs_src):
            problem = _check_sidecar(side["path"])
            if problem:
                side_reason = "%s：%s" % (os.path.basename(side["path"]), problem)
                break
            side_target = base_dst + side["suffix"]
            if os.path.lexists(side_target) or _norm(side_target) in targets:
                side_reason = "附属目标已存在：%s" % os.path.basename(side_target)
                break
            try:
                side_size = 0
                if os.path.isfile(side["path"]):
                    side_size = int(os.path.getsize(side["path"]))
            except OSError:
                side_size = 0
            sidecars.append({"path": side["path"], "target": side_target,
                             "suffix": side["suffix"], "size": side_size})
        if side_reason:
            rejected.append({"path": text, "reason": side_reason})
            continue
        if os.path.lexists(target):
            rejected.append({"path": text, "reason": "归档目标已存在：%s"
                             % os.path.relpath(target, state["dir"])})
            continue
        sha, sha_state = _hash_for(abs_src, int(st.st_size), int(st.st_mtime_ns), hashes)
        row = rows_by_key.get(real) or {}
        size = int(st.st_size)
        items.append({
            "_key": real, "path": abs_src,
            "name": str(row.get("name") or os.path.basename(abs_src)),
            "type": str(row.get("type") or ""),
            "root": root_abs, "rel": rel,
            "target": os.path.abspath(target),
            "size": size, "sha256": sha, "sha_state": sha_state,
            "sidecars": sidecars,
            "bundle_bytes": size + sum(int(side["size"]) for side in sidecars),
        })
        targets.add(target_norm)
        if len(items) >= MAX_PLAN_ITEMS:
            rejected.append({"path": "", "reason": "达到单批上限 %d 个，其余未列入" % MAX_PLAN_ITEMS})
            break
    for item in items:
        item.pop("_key", None)
    return {
        "archive": state,
        "items": items,
        "rejected": rejected,
        "warnings": [],
        "totals": {"count": len(items),
                   "bytes": sum(int(item["size"]) for item in items),
                   "bundle_bytes": sum(int(item["bundle_bytes"]) for item in items),
                   "sidecars": sum(len(item["sidecars"]) for item in items)},
    }


def _clean_entry(raw):
    if not isinstance(raw, dict):
        return None
    path = _text(raw.get("path"), 4096)
    archived = _text(raw.get("archived_path"), 4096)
    if not path or not archived:
        return None
    try:
        size = max(0, int(raw.get("size") or 0))
        archived_at = max(0, int(raw.get("archived_at") or 0))
    except (TypeError, ValueError, OverflowError):
        size, archived_at = 0, 0
    sidecars = []
    for suffix in raw.get("sidecars") or []:
        text = _text(suffix, 40)
        if text and manifest_suffix_ok(text) and text not in sidecars:
            sidecars.append(text)
        if len(sidecars) >= MAX_SIDECARS:
            break
    sha = str(raw.get("sha256") or "").strip().lower()
    return {
        "path": path, "archived_path": archived,
        "name": _text(raw.get("name"), 500) or os.path.basename(path),
        "type": _text(raw.get("type"), 80),
        "root": _text(raw.get("root"), 4096),
        "rel": _text(raw.get("rel"), 4096),
        "size": size, "sha256": sha if _SHA_RE.fullmatch(sha) else "",
        "sha_state": "known" if _SHA_RE.fullmatch(sha) else "unknown",
        "archived_at": archived_at, "sidecars": sidecars,
    }


def load_manifest(path):
    """只读载入清单；损坏/不支持时返回空清单并给出 warning。"""
    out = {"version": MANIFEST_VERSION, "updated_at": 0, "items": [],
           "warnings": [], "unsupported": False}
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
    except FileNotFoundError:
        return out
    except Exception as e:
        out["warnings"].append("归档清单读取失败，已按空清单处理：%s" % _text(e, 160))
        return out
    if not isinstance(raw, dict) or raw.get("version") not in (MANIFEST_VERSION, str(MANIFEST_VERSION)):
        out["unsupported"] = True
        out["warnings"].append("归档清单版本不支持，已按空清单处理")
        return out
    seen = set()
    for entry in list(raw.get("items") or [])[:MAX_MANIFEST_ITEMS]:
        clean = _clean_entry(entry)
        if not clean:
            continue
        key = _norm(clean["path"])
        if key in seen:
            continue
        seen.add(key)
        out["items"].append(clean)
    out["updated_at"] = int(raw.get("updated_at") or 0)
    return out


def save_manifest(path, data, now=None):
    payload = {
        "version": MANIFEST_VERSION,
        "updated_at": int(now if now is not None else time.time()),
        "items": list((data or {}).get("items") or [])[:MAX_MANIFEST_ITEMS],
    }
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _entry_dict(item, now):
    return {
        "path": item["path"], "archived_path": item["target"],
        "name": item["name"], "type": item["type"],
        "root": item["root"], "rel": item["rel"],
        "size": item["size"], "sha256": item["sha256"],
        "archived_at": int(now), "sidecars": [side["suffix"] for side in item["sidecars"]],
    }


def _move(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.move(src, dst)


def _rollback(moved):
    failed = []
    for src, dst in reversed(moved):
        try:
            if os.path.lexists(dst) and not os.path.lexists(src):
                os.makedirs(os.path.dirname(src), exist_ok=True)
                shutil.move(dst, src)
            elif os.path.lexists(dst):
                failed.append(dst)
        except OSError:
            failed.append(dst)
    return failed


def _apply_pairs(item):
    return [(item["path"], item["target"])] + [
        (side["path"], side["target"]) for side in item["sidecars"]]


def apply(items, manifest_file, now=None):
    """执行归档：先整批校验，再移动；清单写入失败会回滚已移动文件。"""
    items = [item for item in items or [] if isinstance(item, dict) and item.get("path")]
    if not items:
        return {"ok": False, "msg": "没有要归档的模型"}
    if len(items) > MAX_PLAN_ITEMS:
        return {"ok": False, "msg": "一次最多归档 %d 个模型" % MAX_PLAN_ITEMS}
    data = load_manifest(manifest_file)
    warnings = list(data.get("warnings") or [])
    if data.get("unsupported"):
        return {"ok": False, "msg": "归档清单版本不支持，未执行任何操作"}
    now = int(now if now is not None else time.time())
    known = {_norm(entry["path"]) for entry in data["items"]}
    rejected = []
    for item in items:
        reason = ""
        if _norm(item["path"]) in known:
            reason = "该模型已在归档清单中"
        elif not os.path.isfile(item["path"]) or _is_reparse(item["path"]):
            reason = "源文件不存在或为链接"
        elif os.path.lexists(item["target"]):
            reason = "归档目标已存在"
        else:
            for side in item.get("sidecars") or []:
                if _check_sidecar(side["path"]):
                    reason = "附属文件状态已变化：%s" % os.path.basename(side["path"])
                    break
                if os.path.lexists(side["target"]):
                    reason = "附属目标已存在：%s" % os.path.basename(side["target"])
                    break
        if reason:
            rejected.append({"path": item["path"], "reason": reason})
    if rejected:
        return {"ok": False, "rejected": rejected[:50],
                "msg": "有 %d 个模型不再符合归档条件；未执行任何操作" % len(rejected)}
    moved, entries = [], []
    try:
        for item in items:
            for src, dst in _apply_pairs(item):
                _move(src, dst)
                moved.append((src, dst))
            entries.append(_entry_dict(item, now))
        data["items"] = (data["items"] + entries)[:MAX_MANIFEST_ITEMS]
        save_manifest(manifest_file, data, now)
    except Exception as e:
        failed = _rollback(moved)
        return {"ok": False, "msg": "归档失败：%s" % _text(e, 200),
                "rolled_back": len(moved) - len(failed),
                "rollback_failed": failed[:20]}
    return {"ok": True, "archived": [item["path"] for item in items],
            "count": len(items), "warnings": warnings}


def _restore_pairs(entry):
    base_orig = os.path.splitext(entry["path"])[0]
    base_arch = os.path.splitext(entry["archived_path"])[0]
    return [(entry["archived_path"], entry["path"])] + [
        (base_arch + suffix, base_orig + suffix) for suffix in entry.get("sidecars") or []]


def _restore_problem(entry):
    archived = entry["archived_path"]
    if _is_reparse(archived) or not os.path.isfile(archived):
        return "归档文件已不存在或为链接"
    parent = os.path.dirname(entry["path"])
    if not os.path.isdir(parent):
        return "原目录不存在"
    if _is_reparse(parent):
        return "原目录是符号链接或 junction"
    if os.path.lexists(entry["path"]):
        return "原位置已有同名文件"
    for archived_side, original_side in _restore_pairs(entry)[1:]:
        if example_media.is_legacy_images_dir(archived_side):
            if _is_reparse(archived_side) or not os.path.isdir(archived_side):
                return "归档附属目录缺失：%s" % os.path.basename(archived_side)
        elif _is_reparse(archived_side) or not os.path.isfile(archived_side):
            return "归档附属文件缺失：%s" % os.path.basename(archived_side)
        if os.path.lexists(original_side):
            return "原位置已有同名附属文件：%s" % os.path.basename(original_side)
    return ""


def manifest_listing(manifest):
    """清单 → UI 可用的只读状态（是否仍可恢复、为何不可）。"""
    out = []
    for entry in (manifest or {}).get("items") or []:
        problem = _restore_problem(entry)
        item = dict(entry)
        archived = entry["archived_path"]
        item["archived_exists"] = not _is_reparse(archived) and os.path.isfile(archived)
        item["restorable"] = not problem
        item["reason"] = problem
        out.append(item)
    return out


def restore_candidates(manifest, paths):
    keys = {_norm(path) for path in paths or [] if str(path or "").strip()}
    items, rejected = [], []
    for entry in (manifest or {}).get("items") or []:
        if _norm(entry["path"]) not in keys:
            continue
        problem = _restore_problem(entry)
        if problem:
            rejected.append({"path": entry["path"], "reason": problem})
            continue
        items.append({
            "path": entry["path"], "archived_path": entry["archived_path"],
            "name": entry["name"], "type": entry["type"], "size": entry["size"],
            "sha256": entry["sha256"], "sha_state": entry["sha_state"],
            "archived_at": entry["archived_at"], "sidecars": list(entry["sidecars"]),
            "pairs": _restore_pairs(entry),
        })
    wanted = len(keys)
    if wanted and len(items) + len(rejected) < wanted:
        found = {_norm(item["path"]) for item in items} | {_norm(item["path"]) for item in rejected}
        for key in sorted(keys - found):
            rejected.append({"path": key, "reason": "没有该归档记录"})
    return {"items": items, "rejected": rejected,
            "totals": {"count": len(items),
                       "bytes": sum(int(item["size"]) for item in items)}}


def apply_restore(items, manifest_file, now=None):
    """恢复：整批校验后移回原位置，成功才从清单移除；失败回滚。"""
    items = [item for item in items or [] if isinstance(item, dict) and item.get("pairs")]
    if not items:
        return {"ok": False, "msg": "没有要恢复的模型"}
    data = load_manifest(manifest_file)
    warnings = list(data.get("warnings") or [])
    if data.get("unsupported"):
        return {"ok": False, "msg": "归档清单版本不支持，未执行任何操作"}
    by_key = {_norm(entry["path"]): entry for entry in data["items"]}
    rejected = []
    for item in items:
        entry = by_key.get(_norm(item["path"]))
        if not entry:
            rejected.append({"path": item["path"], "reason": "没有该归档记录"})
            continue
        problem = _restore_problem(entry)
        if problem:
            rejected.append({"path": item["path"], "reason": problem})
    if rejected:
        return {"ok": False, "rejected": rejected[:50],
                "msg": "有 %d 个模型不再符合恢复条件；未执行任何操作" % len(rejected)}
    now = int(now if now is not None else time.time())
    moved = []
    try:
        for item in items:
            for src, dst in item["pairs"]:
                _move(src, dst)
                moved.append((src, dst))
        restored_keys = {_norm(item["path"]) for item in items}
        data["items"] = [entry for entry in data["items"]
                         if _norm(entry["path"]) not in restored_keys]
        save_manifest(manifest_file, data, now)
    except Exception as e:
        failed = _rollback(moved)
        return {"ok": False, "msg": "恢复失败：%s" % _text(e, 200),
                "rolled_back": len(moved) - len(failed),
                "rollback_failed": failed[:20]}
    return {"ok": True, "restored": [item["path"] for item in items],
            "count": len(items), "warnings": warnings}
