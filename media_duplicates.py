# -*- coding: utf-8 -*-
"""媒体库近重复图片检测：dHash 8×8 指纹、增量缓存与只读分组。

只读媒体文件，不写资源库数据库，不移动/删除任何文件。唯一的写盘是 APP_DIR 下的
指纹缓存（原子替换）；缓存损坏只降级为空缓存并告警。
"""
import json
import os
import re
import tempfile
import time

ALGO = "dhash8-v1"
INDEX_VERSION = 1
MAX_INDEX_FILES = 20000
MAX_HASH_FILES = 2000
MAX_HASH_SECONDS = 12.0
MAX_PAIR_CHECKS = 2000000
MAX_GROUPS = 80
MAX_MEMBERS = 30
MIN_SIDE = 16
MAX_SIMILAR_FILES = 500
MAX_SIMILAR_SECONDS = 8.0
MAX_SIMILAR_LIMIT = 50
MAX_SIMILAR_DISTANCE = 16
_HASH_RE = re.compile(r"[0-9a-f]{16}")


def norm_path(path):
    return os.path.normcase(os.path.realpath(os.path.abspath(str(path or ""))))


def _text(value, limit=4096):
    return str(value or "").replace("\x00", "")[:limit]


def _int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def normalize_threshold(value):
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return 8
    return max(0, min(16, number))


def dhash_file(path):
    """返回 {ok, hash, width, height} 或 {ok:False, reason, msg}；只读打开图片。"""
    try:
        from PIL import Image, ImageOps
    except Exception as e:
        return {"ok": False, "reason": "pil", "msg": "缺少 Pillow：%s" % str(e)[:120]}
    try:
        with Image.open(path) as image:
            try:
                image.draft("L", (64, 64))
            except Exception:
                pass
            image = ImageOps.exif_transpose(image)
            width, height = image.size
            if width < MIN_SIDE or height < MIN_SIDE:
                return {"ok": False, "reason": "small",
                        "msg": "图片小于 %d×%d" % (MIN_SIDE, MIN_SIDE),
                        "width": width, "height": height}
            gray = image.convert("L")
            resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
            small = gray.resize((9, 8), resample)
            pixels = small.tobytes()
    except Exception as e:
        return {"ok": False, "reason": "unreadable", "msg": str(e)[:160]}
    bits = 0
    for row in range(8):
        base = row * 9
        for col in range(8):
            bits = (bits << 1) | (1 if pixels[base + col] > pixels[base + col + 1] else 0)
    return {"ok": True, "hash": "%016x" % bits, "width": width, "height": height}


def empty_cache():
    return {"version": INDEX_VERSION, "algo": ALGO, "updated_at": 0, "entries": {}}


def load_cache(path):
    """返回 ({...entries...}, warnings)；损坏/版本不符按空缓存处理。"""
    data = empty_cache()
    warnings = []
    try:
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
    except FileNotFoundError:
        return data, warnings
    except Exception as e:
        return data, ["指纹缓存读取失败，已按空缓存处理：%s" % str(e)[:160]]
    if not isinstance(raw, dict) or _int(raw.get("version")) != INDEX_VERSION:
        return data, ["指纹缓存版本不支持，已按空缓存处理"]
    entries = raw.get("entries")
    if not isinstance(entries, dict):
        return data, ["指纹缓存 entries 无效，已按空缓存处理"]
    clean = {}
    for key, item in list(entries.items())[:MAX_INDEX_FILES]:
        if not isinstance(item, dict):
            continue
        digest = str(item.get("dhash") or "").strip().lower()
        if item.get("algo") != ALGO or not _HASH_RE.fullmatch(digest):
            continue
        path_text = _text(item.get("path"))
        if not path_text:
            continue
        clean[str(key)] = {
            "path": path_text,
            "size": max(0, _int(item.get("size"))),
            "mtime_ns": max(0, _int(item.get("mtime_ns"))),
            "width": max(0, _int(item.get("width"))),
            "height": max(0, _int(item.get("height"))),
            "dhash": digest,
            "algo": ALGO,
            "at": max(0, _int(item.get("at"))),
        }
    if len(entries) > MAX_INDEX_FILES:
        warnings.append("指纹缓存超过 %d 条，已截断" % MAX_INDEX_FILES)
    data["entries"] = clean
    data["updated_at"] = max(0, _int(raw.get("updated_at")))
    return data, warnings


def save_cache(path, entries, active_keys=None):
    """原子写入指纹缓存；active_keys 给定时只保留仍在该集合里的条目。"""
    warnings = []
    entries = entries if isinstance(entries, dict) else {}
    kept = {}
    active = set(active_keys) if active_keys is not None else None
    for key, item in entries.items():
        if not isinstance(item, dict):
            continue
        if active is not None and key not in active:
            continue
        kept[str(key)] = item
    if len(kept) > MAX_INDEX_FILES:
        ordered = sorted(kept.items(), key=lambda kv: _int(kv[1].get("at")), reverse=True)
        kept = dict(ordered[:MAX_INDEX_FILES])
        warnings.append("指纹缓存超过 %d 条，已按最近使用截断" % MAX_INDEX_FILES)
    payload = {"version": INDEX_VERSION, "algo": ALGO, "updated_at": int(time.time()),
               "entries": kept}
    folder = os.path.dirname(os.path.abspath(path))
    try:
        if folder:
            os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=folder or None, prefix=".cft-dup-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(payload, handle, ensure_ascii=False)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
    except Exception as e:
        warnings.append("指纹缓存保存失败（本次结果仍可用）：%s" % str(e)[:160])
    return warnings


def _fresh(entry, item):
    return bool(entry and entry.get("algo") == ALGO
                and _int(entry.get("size")) == item["size"]
                and _int(entry.get("mtime_ns")) == item["mtime_ns"]
                and _HASH_RE.fullmatch(str(entry.get("dhash") or "")))


def _normalize_rows(rows):
    items = []
    stats = {"missing": 0, "no_path": 0}
    for raw in rows or []:
        if not isinstance(raw, dict):
            continue
        path = _text(raw.get("path"))
        if not path:
            stats["no_path"] += 1
            continue
        if not os.path.isfile(path):
            stats["missing"] += 1
            continue
        try:
            stat = os.stat(path)
        except OSError:
            stats["missing"] += 1
            continue
        size = _int(raw.get("size"), -1)
        if size < 0:
            size = _int(stat.st_size)
        mtime_ns = _int(raw.get("mtime_ns"))
        if mtime_ns <= 0:
            mtime_ns = _int(stat.st_mtime_ns)
        item = {
            "id": _int(raw.get("id")),
            "path": path,
            "key": norm_path(path),
            "name": _text(raw.get("filename") or raw.get("name") or os.path.basename(path), 500),
            "relpath": _text(raw.get("relpath"), 2000),
            "size": max(0, size),
            "mtime_ns": max(0, mtime_ns),
            "mtime": _int(stat.st_mtime),
            "width": max(0, _int(raw.get("width"))),
            "height": max(0, _int(raw.get("height"))),
            "starred": bool(raw.get("starred")),
        }
        items.append(item)
    return items, stats


def _popcount(value):
    try:
        return value.bit_count()
    except AttributeError:
        return bin(value).count("1")


def _bands(threshold):
    count = max(1, min(64, threshold + 1))
    base, extra = divmod(64, count)
    out = []
    start = 0
    for index in range(count):
        width = base + (1 if index < extra else 0)
        out.append((start, width))
        start += width
    return out


def _pair_components(items, threshold, max_pairs=MAX_PAIR_CHECKS):
    """位段分桶 + 精确汉明比较；返回 {root: [索引]} 与是否因上限截断。"""
    parent = list(range(len(items)))

    def find(node):
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    buckets = {}
    for index, item in enumerate(items):
        value = int(item["dhash"], 16)
        for band_index, (shift, width) in enumerate(_bands(threshold)):
            mask = (1 << width) - 1
            buckets.setdefault((band_index, (value >> shift) & mask), []).append(index)
    seen = set()
    checks = 0
    truncated = False
    for members in buckets.values():
        if len(members) < 2:
            continue
        for i in range(len(members)):
            a = members[i]
            for j in range(i + 1, len(members)):
                b = members[j]
                key = (a, b) if a < b else (b, a)
                if key in seen:
                    continue
                seen.add(key)
                checks += 1
                if checks > max_pairs:
                    truncated = True
                    break
                if _popcount(int(items[a]["dhash"], 16) ^ int(items[b]["dhash"], 16)) <= threshold:
                    union(a, b)
            if truncated:
                break
        if truncated:
            break
    groups = {}
    for index in range(len(items)):
        groups.setdefault(find(index), []).append(index)
    return list(groups.values()), truncated, checks


def _keeper_key(item):
    pixels = max(0, _int(item.get("width"))) * max(0, _int(item.get("height")))
    return (0 if item.get("starred") else 1, -pixels, -_int(item.get("size")),
            -_int(item.get("mtime_ns")), str(item.get("path") or "").casefold())


def _keeper_reason(keeper, members):
    others = [m for m in members if m is not keeper]
    if keeper.get("starred") and any(not m.get("starred") for m in others):
        return "已收藏"
    pixels = lambda m: max(0, _int(m.get("width"))) * max(0, _int(m.get("height")))
    if pixels(keeper) > max([pixels(m) for m in others] or [0]):
        return "分辨率最高"
    if _int(keeper.get("size")) > max([_int(m.get("size")) for m in others] or [0]):
        return "体积最大"
    if _int(keeper.get("mtime_ns")) > max([_int(m.get("mtime_ns")) for m in others] or [0]):
        return "修改时间最新"
    return "路径排序靠前"


def _public_member(item, keeper=None):
    out = {
        "id": item["id"], "path": item["path"], "name": item["name"],
        "relpath": item["relpath"], "size": item["size"],
        "mtime": item["mtime"], "starred": bool(item["starred"]),
        "width": item["width"], "height": item["height"],
        "dhash": item["dhash"],
    }
    if keeper is not None:
        out["is_keeper"] = item is keeper
    return out


def _build_groups(items, threshold, max_groups=MAX_GROUPS, max_members=MAX_MEMBERS):
    components, pairs_truncated, checks = _pair_components(items, threshold)
    groups = []
    for component in components:
        if len(component) < 2:
            continue
        members = [items[i] for i in component]
        members.sort(key=_keeper_key)
        keeper = members[0]
        total = sum(_int(m["size"]) for m in members)
        burned = max(0, total - _int(keeper["size"]))
        unique_hashes = {m["dhash"] for m in members}
        public = []
        for member in members[:max_members]:
            entry = _public_member(member, keeper)
            if member is keeper:
                entry["keeper_reason"] = _keeper_reason(keeper, members)
            public.append(entry)
        groups.append({
            "key": keeper["path"],
            "count": len(members),
            "bytes": total,
            "wasted": burned,
            "identical_hash": len(unique_hashes) == 1,
            "keeper": public[0],
            "members": public,
            "truncated": len(members) > max_members,
        })
    groups.sort(key=lambda g: (-g["wasted"], -g["count"], g["key"].casefold()))
    total_wasted = sum(g["wasted"] for g in groups)
    total_groups = len(groups)
    payload = groups[:max_groups]
    return {
        "groups": payload,
        "totals": {
            "groups": total_groups,
            "wasted_bytes": total_wasted,
            "identical_groups": sum(1 for g in groups if g["identical_hash"]),
        },
        "truncated": {"groups": total_groups > max_groups,
                      "members": any(g["truncated"] for g in groups),
                      "pairs": pairs_truncated,
                      "pair_checks": checks},
    }


def similar(rows, cache=None, target_id=0, limit=20, refresh=False,
            max_files=MAX_SIMILAR_FILES, max_seconds=MAX_SIMILAR_SECONDS, now=None):
    """以一张在册图片为基准找相似：只读比较 dHash，返回最接近的前 N 张。

    缓存 dict 不被修改；新指纹放在 cache_updates 里。只写缓存由调用方负责。
    """
    cache = cache if isinstance(cache, dict) else {}
    limit = max(1, min(MAX_SIMILAR_LIMIT, _int(limit, 20) or 20))
    items, raw_stats = _normalize_rows(rows)
    target = next((item for item in items if item["id"] == _int(target_id)), None)
    if target is None:
        return {"ok": False, "msg": "目标条目不在当前资源范围内或不是图片",
                "target": None, "matches": [], "totals": {}, "truncated": {},
                "warnings": [], "cache_updates": {}}
    stamp = int(now if now is not None else time.time())
    updates = {}
    reused = 0
    computed = 0
    skipped = {"small": 0, "unreadable": 0, "pil": 0}

    def apply_hash(item, digest, width=None, height=None):
        item["dhash"] = digest
        if width:
            item["width"] = _int(width) or item["width"]
        if height:
            item["height"] = _int(height) or item["height"]

    def cached(item):
        entry = cache.get(item["key"])
        if not refresh and _fresh(entry, item):
            apply_hash(item, entry["dhash"], entry.get("width"), entry.get("height"))
            return True
        return False

    if not cached(target):
        result = dhash_file(target["path"])
        computed += 1
        if not result.get("ok"):
            return {"ok": False, "msg": "目标图片无法生成指纹：%s"
                    % (result.get("msg") or "无法解码"), "target": None, "matches": [],
                    "totals": {}, "truncated": {}, "warnings": [], "cache_updates": {}}
        apply_hash(target, result["hash"], result.get("width"), result.get("height"))
        updates[target["key"]] = {
            "path": target["path"], "size": target["size"], "mtime_ns": target["mtime_ns"],
            "width": target["width"], "height": target["height"],
            "dhash": result["hash"], "algo": ALGO, "at": stamp,
        }
    else:
        reused += 1

    pending = []
    for item in items:
        if item is target:
            continue
        if cached(item):
            reused += 1
        else:
            pending.append(item)
    pending.sort(key=lambda m: (-_int(m["mtime_ns"]), str(m["path"]).casefold()))
    file_limit = max(0, _int(max_files, MAX_SIMILAR_FILES))
    budget = max(0.0, float(max_seconds or 0))
    started = time.monotonic()
    budget_hit = False
    candidate_done = 0
    for item in pending[:file_limit]:
        if time.monotonic() - started >= budget:
            budget_hit = True
            break
        result = dhash_file(item["path"])
        computed += 1
        candidate_done += 1
        if not result.get("ok"):
            reason = str(result.get("reason") or "unreadable")
            skipped[reason if reason in skipped else "unreadable"] += 1
            continue
        apply_hash(item, result["hash"], result.get("width"), result.get("height"))
        updates[item["key"]] = {
            "path": item["path"], "size": item["size"], "mtime_ns": item["mtime_ns"],
            "width": item["width"], "height": item["height"],
            "dhash": result["hash"], "algo": ALGO, "at": stamp,
        }
    stale_used = 0
    if refresh:
        for item in pending[candidate_done:]:
            entry = cache.get(item["key"])
            if _fresh(entry, item):
                apply_hash(item, entry["dhash"], entry.get("width"), entry.get("height"))
                reused += 1
                stale_used += 1

    target_value = int(target["dhash"], 16)
    ranked = []
    for item in items:
        if item is target or not item.get("dhash"):
            continue
        distance = _popcount(target_value ^ int(item["dhash"], 16))
        if distance <= MAX_SIMILAR_DISTANCE:
            pixels = max(0, _int(item.get("width"))) * max(0, _int(item.get("height")))
            ranked.append((distance, -pixels, -_int(item.get("size")),
                           -_int(item.get("mtime_ns")), item["name"].casefold(), item))
    ranked.sort(key=lambda row: row[:5])
    matches = []
    for distance, _pixels, _size, _mtime, _name, item in ranked[:limit]:
        entry = _public_member(item)
        entry["distance"] = distance
        entry["level"] = "very_close" if distance <= 8 else "close"
        matches.append(entry)
    hashed = sum(1 for item in items if item.get("dhash"))
    warnings = []
    if raw_stats["missing"]:
        warnings.append("有 %d 个索引行在磁盘上找不到文件，未参与比较" % raw_stats["missing"])
    if skipped["small"]:
        warnings.append("有 %d 张图片小于 %d×%d，已跳过" % (
            skipped["small"], MIN_SIDE, MIN_SIDE))
    if skipped["unreadable"]:
        warnings.append("有 %d 张图片无法解码，已跳过" % skipped["unreadable"])
    if skipped["pil"]:
        warnings.append("缺少 Pillow，无法生成图片指纹")
    unhashed = len(items) - hashed
    if unhashed:
        warnings.append("还有 %d 张图片未生成指纹；本次只比较已指纹的 %d 张" % (unhashed, hashed))
    if budget_hit or len(pending) > file_limit:
        warnings.append("本次补算有上限，未覆盖的图片下次「重新检测」会继续补齐")
    if stale_used:
        warnings.append("刷新预算用完，%d 张图片仍使用旧指纹（文件未变，结果仍有效）" % stale_used)
    if not ranked:
        warnings.append("没有找到距离 ≤%d 的相似图片" % MAX_SIMILAR_DISTANCE)
    return {
        "ok": True,
        "target": _public_member(target),
        "matches": matches,
        "totals": {
            "images": len(items), "hashed": hashed, "computed": computed,
            "reused": reused, "unhashed": unhashed,
            "matches": len(ranked), "shown": len(matches),
            "skipped_missing": raw_stats["missing"],
            "skipped_small": skipped["small"],
            "skipped_unreadable": skipped["unreadable"],
        },
        "truncated": {"matches": len(ranked) > limit,
                      "budget": budget_hit,
                      "max_files": len(pending) > file_limit},
        "warnings": warnings,
        "cache_updates": updates,
    }


def plan(rows, cache=None, threshold=8, refresh=False,
         max_files=MAX_HASH_FILES, max_seconds=MAX_HASH_SECONDS, now=None):
    """只读分组。缓存 dict 不被修改；新指纹放在返回的 cache_updates 里。

    返回 {ok, groups, totals, truncated, warnings, cache_updates}。
    """
    threshold = normalize_threshold(threshold)
    cache = cache if isinstance(cache, dict) else {}
    items, raw_stats = _normalize_rows(rows)
    reused = 0
    pending = []
    for item in items:
        entry = cache.get(item["key"])
        if not refresh and _fresh(entry, item):
            item["dhash"] = entry["dhash"]
            if not item["width"]:
                item["width"] = _int(entry.get("width"))
            if not item["height"]:
                item["height"] = _int(entry.get("height"))
            reused += 1
        else:
            pending.append(item)
    pending.sort(key=lambda m: (-_int(m["mtime_ns"]), str(m["path"]).casefold()))
    limit = max(0, _int(max_files, MAX_HASH_FILES))
    budget = max(0.0, float(max_seconds or 0))
    started = time.monotonic()
    computed = 0
    skipped = {"small": 0, "unreadable": 0, "pil": 0}
    updates = {}
    budget_hit = False
    stamp = int(now if now is not None else time.time())
    for item in pending[:limit]:
        if time.monotonic() - started >= budget:
            budget_hit = True
            break
        result = dhash_file(item["path"])
        computed += 1
        if not result.get("ok"):
            reason = str(result.get("reason") or "unreadable")
            skipped[reason if reason in skipped else "unreadable"] += 1
            continue
        item["dhash"] = result["hash"]
        item["width"] = _int(result.get("width")) or item["width"]
        item["height"] = _int(result.get("height")) or item["height"]
        updates[item["key"]] = {
            "path": item["path"], "size": item["size"], "mtime_ns": item["mtime_ns"],
            "width": item["width"], "height": item["height"],
            "dhash": result["hash"], "algo": ALGO, "at": stamp,
        }
    # 刷新模式预算用完：旧指纹仍与 size/mtime 匹配时继续使用，绝不把已指纹条目变回未知
    stale_used = 0
    if refresh:
        for item in pending[computed:]:
            entry = cache.get(item["key"])
            if _fresh(entry, item):
                item["dhash"] = entry["dhash"]
                if not item["width"]:
                    item["width"] = _int(entry.get("width"))
                if not item["height"]:
                    item["height"] = _int(entry.get("height"))
                reused += 1
                stale_used += 1
    hashed = [item for item in items if item.get("dhash")]
    unhashed = len(items) - len(hashed)
    result = _build_groups(hashed, threshold)
    warnings = []
    if raw_stats["missing"]:
        warnings.append("有 %d 个索引行在磁盘上找不到文件，未参与检测" % raw_stats["missing"])
    if raw_stats["no_path"]:
        warnings.append("有 %d 个索引行没有路径，未参与检测" % raw_stats["no_path"])
    if skipped["small"]:
        warnings.append("有 %d 张图片小于 %d×%d，已跳过" % (
            skipped["small"], MIN_SIDE, MIN_SIDE))
    if skipped["unreadable"]:
        warnings.append("有 %d 张图片无法解码，已跳过" % skipped["unreadable"])
    if skipped["pil"]:
        warnings.append("缺少 Pillow，无法生成图片指纹")
    if unhashed:
        warnings.append("还有 %d 张图片未生成指纹；再检测一次会继续补齐" % unhashed)
    if result["truncated"]["pairs"]:
        warnings.append("候选对超过 %d 组，分组结果可能不完整" % MAX_PAIR_CHECKS)
    if stale_used:
        warnings.append("刷新预算用完，%d 张图片仍使用旧指纹（文件未变，结果仍有效）" % stale_used)
    if len(hashed) < 2:
        warnings.append("已指纹图片不足 2 张，无法分组")
    elif not result["groups"]:
        warnings.append("当前已指纹范围内没有发现近似重复图片")
    result.update({
        "ok": True,
        "threshold": threshold,
        "totals": dict(result["totals"], **{
            "images": len(items), "hashed": len(hashed), "computed": computed,
            "reused": reused, "unhashed": unhashed,
            "skipped_missing": raw_stats["missing"],
            "skipped_small": skipped["small"],
            "skipped_unreadable": skipped["unreadable"],
        }),
        "truncated": dict(result["truncated"], **{
            "hash_budget": bool(budget_hit),
            "max_files": len(pending) > limit,
        }),
        "warnings": warnings,
        "cache_updates": updates,
    })
    return result
