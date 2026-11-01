# -*- coding: utf-8 -*-
"""模型内容哈希索引与完整性体检。

只读模型文件：分块 SHA256、safetensors 头校验、旧格式 pickle 前缀静态扫描、
侧车 SHA256 对账与孤儿 .part 检查。不联网、不执行代码、不修改/删除模型文件。

示例媒体摊平（2026-10-29 决策）：帧文件与权重同目录（`<主干>_image_NN.jpg`），命名与归属判据
一律取自 example_media，本模块不自己拼正则；历史 `<主干>.images/` 目录不迁移，读侧继续认它。
"""
import hashlib
import json
import os
import pickletools
import re
import stat
import struct
import tempfile
import time

import example_media
import model_manager
import modelspec_meta
from comfy_metadata import WEIGHT_SUFFIXES

INDEX_VERSION = 1
CHUNK_SIZE = 1024 * 1024
MAX_SAFETENSORS_HEADER = 16 * 1024 * 1024
MAX_PICKLE_SCAN = 4 * 1024 * 1024
MAX_REPORT_FILES = 200
MAX_PART_FILES = 200
MAX_INDEX_FILES = 200000
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_WEIGHT_EXT = tuple(sorted(set(WEIGHT_SUFFIXES) | {".sft"}))
_DANGEROUS = frozenset({
    "GLOBAL", "STACK_GLOBAL", "REDUCE", "INST", "OBJ", "NEWOBJ", "NEWOBJ_EX",
    "BUILD", "PERSID", "BINPERSID", "EXT1", "EXT2", "EXT4",
})
SIDECAR_SUFFIXES = (".civitai.info", ".info.json", ".preview.png", ".preview.jpg",
                    ".preview.webp", "_评论.txt")
MAX_CLEANUP_ROWS = 20000
MAX_CLEANUP_ORPHANS = 500


def _text(value, limit=4000):
    return str(value or "").replace("\x00", "")[:limit]


def norm_path(path):
    return os.path.normcase(os.path.realpath(os.path.abspath(str(path or ""))))


def norm_roots(roots):
    out, seen = [], set()
    for root in roots if isinstance(roots, (list, tuple)) else []:
        if not str(root or "").strip():
            continue
        real = norm_path(root)
        if real in seen or not os.path.isdir(real):
            continue
        seen.add(real)
        out.append(real)
    return out


def within_roots(path, roots):
    real = norm_path(path)
    for root in roots or []:
        if real == root or real.startswith(root + os.sep):
            return True
    return False


def is_weight_file(path):
    return os.path.splitext(str(path or ""))[1].lower() in _WEIGHT_EXT


def empty_index():
    return {"version": INDEX_VERSION, "updated_at": 0, "roots": [], "entries": {}}


def load_index(path):
    warnings = []
    data = empty_index()
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        return data, warnings
    except Exception as e:
        return data, ["内容索引读取失败，已按空索引处理：%s" % str(e)[:160]]
    if not isinstance(raw, dict) or raw.get("version") not in (INDEX_VERSION, str(INDEX_VERSION)):
        return data, ["内容索引版本不支持，已按空索引处理"]
    entries = raw.get("entries")
    if not isinstance(entries, dict):
        return data, ["内容索引 entries 无效，已按空索引处理"]
    clean = {}
    for key, item in list(entries.items())[:MAX_INDEX_FILES]:
        if not isinstance(item, dict):
            continue
        p = _text(item.get("path"), 4096)
        sha = str(item.get("sha256") or "").strip().lower()
        try:
            size = int(item.get("size") or 0)
            mtime = int(item.get("mtime") or 0)
            at = int(item.get("at") or 0)
        except (TypeError, ValueError):
            continue
        if not p or not re.fullmatch(r"[0-9a-f]{64}", sha):
            continue
        clean[str(key)] = {"path": p, "size": max(0, size), "mtime": mtime,
                           "sha256": sha, "at": at}
    if len(entries) > MAX_INDEX_FILES:
        warnings.append("内容索引超过 %d 条，已截断" % MAX_INDEX_FILES)
    data["entries"] = clean
    data["updated_at"] = int(raw.get("updated_at") or 0)
    data["roots"] = [str(x) for x in (raw.get("roots") or []) if str(x or "").strip()]
    return data, warnings


def save_index(path, data):
    payload = {
        "version": INDEX_VERSION,
        "updated_at": int((data or {}).get("updated_at") or time.time()),
        "roots": list((data or {}).get("roots") or []),
        "entries": (data or {}).get("entries") or {},
    }
    folder = os.path.dirname(os.path.abspath(path))
    if folder:
        os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".cft-hash-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def prune_index(data, roots):
    roots = norm_roots(roots)
    entries = (data or {}).setdefault("entries", {})
    removed = 0
    for key in list(entries):
        if not within_roots(entries[key].get("path") or "", roots):
            entries.pop(key, None)
            removed += 1
    data["roots"] = roots
    return removed


def ensure_roots_unchanged(data, roots):
    """只保留当前模型根内的条目；根集合没变时不改动文件。"""
    roots = norm_roots(roots)
    if list((data or {}).get("roots") or []) != roots:
        removed = prune_index(data, roots)
        data["updated_at"] = int(time.time())
        return removed, True
    return 0, False


def file_sha256(path, should_cancel=None):
    """分块 SHA256；取消返回 (None, 已读字节)，不留下任何文件。"""
    h = hashlib.sha256()
    read = 0
    try:
        with open(path, "rb") as f:
            while True:
                if should_cancel and should_cancel():
                    return None, read
                chunk = f.read(CHUNK_SIZE)
                if not chunk:
                    break
                h.update(chunk)
                read += len(chunk)
    except OSError:
        raise
    return h.hexdigest(), read


def _safe_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return -1


def safetensors_check(path):
    size = _safe_size(path)
    out = {"status": "unknown", "header_len": 0, "tensor_count": 0,
           "data_bytes": 0, "file_size": max(0, size), "issues": []}
    if size < 0:
        out["issues"].append("无法读取文件大小")
        return out
    if size == 0:
        out.update({"status": "bad"})
        out["issues"].append("文件为 0 字节")
        return out
    try:
        with open(path, "rb") as f:
            head = f.read(8)
            if len(head) < 8:
                out.update({"status": "bad"})
                out["issues"].append("文件不足 8 字节，无法读取头长度")
                return out
            header_len = struct.unpack("<Q", head)[0]
            out["header_len"] = int(header_len)
            if header_len <= 0 or header_len > MAX_SAFETENSORS_HEADER:
                out.update({"status": "bad"})
                out["issues"].append("safetensors 头长度非法")
                return out
            if 8 + header_len > size:
                out.update({"status": "bad"})
                out["issues"].append("头长度超过文件大小，文件可能被截断")
                return out
            raw = f.read(header_len)
    except OSError as e:
        out["issues"].append("读取失败：%s" % str(e)[:120])
        return out
    if len(raw) != header_len:
        out.update({"status": "bad"})
        out["issues"].append("头部读取不完整，文件可能被截断")
        return out
    try:
        meta = json.loads(raw.decode("utf-8").rstrip(" \x00"))
    except (UnicodeDecodeError, ValueError) as e:
        out.update({"status": "bad"})
        out["issues"].append("头部 JSON 无法解析：%s" % str(e)[:120])
        return out
    if not isinstance(meta, dict):
        out.update({"status": "bad"})
        out["issues"].append("头部不是 JSON 对象")
        return out
    data_bytes = size - 8 - header_len
    out["data_bytes"] = data_bytes
    max_end = 0
    bad = 0
    tensors = 0
    for name, item in meta.items():
        if name == "__metadata__":
            continue
        tensors += 1
        if not isinstance(item, dict):
            bad += 1
            continue
        offsets = item.get("data_offsets")
        if (not isinstance(offsets, list) or len(offsets) != 2
                or any(isinstance(x, bool) or not isinstance(x, int) for x in offsets)):
            bad += 1
            continue
        start, end = offsets
        if start < 0 or end < start:
            bad += 1
            continue
        max_end = max(max_end, end)
        if end > data_bytes:
            bad += 1
    out["tensor_count"] = tensors
    if bad:
        out.update({"status": "bad"})
        out["issues"].append("%d 个张量的 data_offsets 越界或格式无效" % bad)
    elif max_end > data_bytes:
        out.update({"status": "bad"})
        out["issues"].append("张量数据越过文件末尾，文件可能被截断")
    else:
        out["status"] = "ok"
    return out


def pickle_scan(path):
    size = _safe_size(path)
    out = {"status": "skipped", "scanned_bytes": 0, "partial": False,
           "complete": False, "opcodes": {}, "dangerous": [], "issues": []}
    if size <= 0:
        out["status"] = "unknown"
        out["issues"].append("文件为空或无法读取")
        return out
    limit = min(size, MAX_PICKLE_SCAN)
    try:
        with open(path, "rb") as f:
            data = f.read(limit)
    except OSError as e:
        out["status"] = "unknown"
        out["issues"].append("读取失败：%s" % str(e)[:120])
        return out
    out["scanned_bytes"] = len(data)
    out["partial"] = size > len(data)
    dangerous, counts = [], {}
    last = 0
    stopped = False
    try:
        for opcode, _arg, pos in pickletools.genops(data):
            last = pos
            name = opcode.name
            counts[name] = counts.get(name, 0) + 1
            if name in _DANGEROUS and name not in dangerous:
                dangerous.append(name)
            if name == "STOP":
                stopped = True
                break
    except Exception as e:
        out["status"] = "unknown"
        out["issues"].append("前缀不是完整 pickle（可能是 ZIP/torch 容器）：%s" % str(e)[:120])
        out["opcodes"] = dict(sorted(counts.items())[:30])
        return out
    out["opcodes"] = dict(sorted(counts.items())[:30])
    out["dangerous"] = dangerous[:20]
    out["complete"] = stopped
    if dangerous:
        out["status"] = "warn"
        out["issues"].append("前缀包含可能执行代码的 pickle opcode：" + ", ".join(dangerous[:8]))
    elif stopped:
        out["status"] = "ok"
    else:
        out["status"] = "unknown"
        out["issues"].append("扫描范围是文件前缀，未在范围内找到 pickle STOP；不能证明后面安全")
    return out


def _sidecar_hash(value):
    s = str(value or "").strip().lower()
    return s if _SHA_RE.fullmatch(s) else ""


def _basename(value):
    return str(value or "").replace("\\", "/").rsplit("/", 1)[-1]


def sidecar_claim(path):
    out = {"info_path": "", "status": "missing", "expected": [],
           "model_id": "", "version_id": "", "file_id": "", "issues": []}
    try:
        info_path = model_manager.find_info_file(path)
    except Exception:
        info_path = None
    if not info_path:
        out["issues"].append("没有 .civitai.info/.info.json 侧车，无法核对官方 SHA256")
        return out
    out["info_path"] = info_path
    try:
        with open(info_path, encoding="utf-8") as f:
            meta = json.load(f)
    except Exception as e:
        out["status"] = "unreadable"
        out["issues"].append("侧车无法读取：%s" % str(e)[:120])
        return out
    if not isinstance(meta, dict):
        out["status"] = "unreadable"
        out["issues"].append("侧车不是 JSON 对象")
        return out
    found = []
    def add(value):
        sha = _sidecar_hash(value)
        if sha and sha not in found:
            found.append(sha)
    add(meta.get("sha256") or meta.get("hash"))
    hashes = meta.get("hashes")
    if isinstance(hashes, dict):
        add(hashes.get("SHA256") or hashes.get("sha256"))
    filename = os.path.basename(path).casefold()
    file_id = ""
    for item in meta.get("files") if isinstance(meta.get("files"), list) else []:
        if not isinstance(item, dict):
            continue
        if _basename(item.get("name")).casefold() != filename:
            continue
        file_id = str(item.get("id") or "")
        item_hashes = item.get("hashes")
        if isinstance(item_hashes, dict):
            add(item_hashes.get("SHA256") or item_hashes.get("sha256"))
    model = meta.get("model") if isinstance(meta.get("model"), dict) else {}
    version = meta.get("version") if isinstance(meta.get("version"), dict) else {}
    out["model_id"] = str(meta.get("modelId") or meta.get("model_id")
                          or model.get("id") or "")
    out["version_id"] = str(meta.get("versionId") or meta.get("version_id")
                            or version.get("id") or "")
    out["file_id"] = file_id or str(meta.get("fileId") or meta.get("file_id") or "")
    out["expected"] = found
    out["status"] = "claims" if found else "no_claim"
    if not found:
        out["issues"].append("侧车里没有与该文件匹配的 SHA256")
    return out


def _add_file(found, path, seen, roots=None):
    if not is_weight_file(path):
        return
    real = norm_path(path)
    if roots is not None and not within_roots(real, roots):
        return
    if real in seen:
        return
    seen.add(real)
    found.append(os.path.normpath(os.path.abspath(path)))


def _prune_dirs(dirnames):
    """模型目录遍历要剪掉的子目录：隐藏目录 + 历史 `<主干>.images`。

    `.images` 是摊平前的示例媒体目录，**存量不迁移**，所以剪目录的规则一条都不能撤：进去走一圈
    只会把别人的截图当成候选文件、还白付一次遍历。摊平后的帧直接躺在模型目录里，靠 `is_weight_file`
    的扩展名判定排除，不靠剪目录。"""
    return [d for d in dirnames
            if not d.startswith(".") and not example_media.is_legacy_images_dir(d)]


def collect_files(paths, roots, max_files=MAX_INDEX_FILES):
    """路径/目录 → 根内权重文件；返回 (files, rejected, truncated)。

    files 保留用户路径的大小写，内部去重/越界判定仍用 norm_path。"""
    raw_roots, seen_roots = [], set()
    for root in roots if isinstance(roots, (list, tuple)) else []:
        text = str(root or "").strip()
        if not text or not os.path.isdir(text):
            continue
        abs_root = os.path.normpath(os.path.abspath(text))
        if norm_path(abs_root) in seen_roots:
            continue
        seen_roots.add(norm_path(abs_root))
        raw_roots.append(abs_root)
    normed_roots = norm_roots(raw_roots)
    wanted = list(paths) if isinstance(paths, (list, tuple)) else ([paths] if paths else [])
    if not wanted:
        wanted = list(raw_roots)
    files, rejected, seen = [], [], set()
    for raw in wanted:
        text = str(raw or "").strip()
        if not text:
            continue
        real = norm_path(text)
        if not within_roots(real, normed_roots):
            rejected.append({"path": text, "reason": "路径不在已配置的模型目录内"})
            continue
        if os.path.isdir(real):
            walk_root = os.path.normpath(os.path.abspath(text))
            if not os.path.isdir(walk_root):
                walk_root = real
            for dirpath, dirnames, filenames in os.walk(walk_root, onerror=lambda _e: None):
                dirnames[:] = _prune_dirs(dirnames)
                for filename in filenames:
                    _add_file(files, os.path.join(dirpath, filename), seen, normed_roots)
                    if len(files) >= max_files:
                        return files, rejected, True
        elif os.path.isfile(real):
            if is_weight_file(real):
                _add_file(files, os.path.abspath(text), seen, normed_roots)
            else:
                rejected.append({"path": text, "reason": "不是模型权重文件"})
        else:
            rejected.append({"path": text, "reason": "文件或目录不存在"})
        if len(files) >= max_files:
            return files, rejected, True
    return files, rejected, False


def find_part_files(roots, active_paths=None, limit=MAX_PART_FILES):
    active = {norm_path(p) for p in (active_paths or [])}
    out, seen_roots = [], set()
    for root in roots if isinstance(roots, (list, tuple)) else []:
        text = str(root or "").strip()
        if not text or not os.path.isdir(text):
            continue
        base = os.path.normpath(os.path.abspath(text))
        if norm_path(base) in seen_roots:
            continue
        seen_roots.add(norm_path(base))
        for dirpath, dirnames, filenames in os.walk(base, onerror=lambda _e: None):
            dirnames[:] = _prune_dirs(dirnames)
            for filename in filenames:
                if not filename.lower().endswith(".part"):
                    continue
                path = os.path.join(dirpath, filename)
                real = norm_path(path)
                if real in active:
                    continue
                try:
                    st = os.stat(real)
                except OSError:
                    continue
                out.append({"path": os.path.normpath(path), "size": int(st.st_size),
                            "mtime": int(st.st_mtime_ns),
                            "base_exists": os.path.isfile(real[:-5])})
                if len(out) >= limit:
                    return out
    return out


def integrity_verdict(issues):
    if any(i.get("severity") == "bad" for i in issues):
        return "bad"
    if any(i.get("severity") == "warn" for i in issues):
        return "warn"
    if any(i.get("severity") == "unknown" for i in issues):
        return "unknown"
    return "ok"


def inspect_file(path, index_entries=None, roots=None):
    """单文件只读体检；不计算哈希（哈希只来自内容索引）。"""
    entries = index_entries or {}
    issues = []
    out = {"path": path, "name": os.path.basename(path), "size": 0, "mtime": 0,
           "index": {"status": "missing", "sha256": "", "at": 0},
           "header": {"status": "skipped", "issues": []},
           "hash": {"status": "unknown", "actual": "", "expected": []},
           "pickle": {"status": "skipped", "issues": []},
           "sidecar": {"status": "missing", "info_path": "", "expected": []},
           "issues": issues, "actions": ["open_folder"]}
    try:
        st = os.stat(path)
    except OSError:
        issues.append({"severity": "bad", "code": "missing", "msg": "文件不存在或无法访问"})
        out["verdict"] = "bad"
        out["actions"] = ["open_folder"]
        return out
    out["size"] = int(st.st_size)
    out["mtime"] = int(st.st_mtime_ns)
    if st.st_size == 0:
        issues.append({"severity": "bad", "code": "empty", "msg": "文件为 0 字节"})
    entry = entries.get(norm_path(path))
    if entry:
        fresh = int(entry.get("size") or 0) == out["size"] and int(entry.get("mtime") or 0) == out["mtime"]
        out["index"] = {"status": "indexed" if fresh else "stale",
                        "sha256": entry.get("sha256") if fresh else "",
                        "at": int(entry.get("at") or 0)}
        if not fresh:
            issues.append({"severity": "info", "code": "index_stale",
                           "msg": "索引记录的 size/mtime 已变化，需要重新计算哈希"})
    else:
        issues.append({"severity": "info", "code": "index_missing",
                       "msg": "尚未计算内容哈希；启动内容索引后可做 SHA256 对账"})
    ext = os.path.splitext(path)[1].lower()
    if ext == ".safetensors":
        header = safetensors_check(path)
        out["header"] = header
        for msg in header.get("issues") or []:
            issues.append({"severity": "bad" if header.get("status") == "bad" else "unknown",
                           "code": "safetensors_header", "msg": msg})
    elif ext in (".ckpt", ".pt", ".pth", ".bin"):
        scan = pickle_scan(path)
        out["pickle"] = scan
        for msg in scan.get("issues") or []:
            severity = "warn" if scan.get("status") == "warn" else "unknown"
            issues.append({"severity": severity, "code": "pickle_scan", "msg": msg})
    else:
        out["header"] = {"status": "skipped", "issues": ["该格式不做 safetensors 头校验"]}
        out["pickle"] = {"status": "skipped", "issues": ["该格式不做 pickle 扫描"]}
    claim = sidecar_claim(path)
    out["sidecar"] = claim
    for msg in claim.get("issues") or []:
        issues.append({"severity": "warn", "code": "sidecar", "msg": msg})
    actual = out["index"].get("sha256") or ""
    expected = claim.get("expected") or []
    annot = modelspec_meta.annotation_of(path) if ext == ".safetensors" else {}
    out["modelspec"] = annot
    if actual:
        out["hash"]["actual"] = actual
        out["hash"]["expected"] = expected
        if expected:
            if actual in expected:
                out["hash"]["status"] = "match"
            elif annot.get("original_sha256") and annot["original_sha256"] in expected:
                # 我们自己往头部写过 modelspec = 字节确实变了，但变之前那份和 C 站档是对得上的。
                # 拿盘上这份去对侧车会把"我们的改写"报成文件损坏（契约 §5），所以认头部那枚锚。
                out["hash"]["status"] = "match_modelspec"
                issues.append({"severity": "info", "code": "sha256_modelspec_annotated",
                               "msg": "已注入 modelspec 头部元数据：盘上 SHA256 与 C 站档不同属预期，"
                                      "改写前那份与侧车一致"})
            else:
                out["hash"]["status"] = "mismatch"
                issues.append({"severity": "bad", "code": "sha256_mismatch",
                               "msg": "文件 SHA256 与侧车声明不一致，文件可能损坏或被替换"})
        else:
            out["hash"]["status"] = "no_claim"
    else:
        out["hash"]["expected"] = expected
        # 没算过哈希就只剩结构校验：不能因为「头没坏」就给 ok。
        issues.append({"severity": "unknown", "code": "hash_unverified",
                       "msg": "尚未计算内容哈希，无法与侧车声明核对"})
    if not actual:
        out["actions"].append("index")
    if out["hash"]["status"] == "mismatch" or out["header"].get("status") == "bad":
        out["actions"].append("redownload")
    if out["size"] == 0 or out["hash"]["status"] == "mismatch":
        out["actions"].append("recycle")
    out["verdict"] = integrity_verdict(issues)
    return out


def _is_reparse(path):
    try:
        if os.path.islink(path):
            return True
        st = os.stat(path, follow_symlinks=False)
    except (OSError, ValueError):
        return False
    return bool(getattr(st, "st_file_attributes", 0) & 0x400)


def _depth_under(path, roots):
    real = norm_path(path)
    for root in roots:
        if real == root:
            return 0
        if real.startswith(root + os.sep):
            return real[len(root):].count(os.sep)
    return 10 ** 6


def _dir_size_limited(path, max_entries=500):
    total = count = 0
    for dirpath, dirnames, filenames in os.walk(path, onerror=lambda _e: None):
        dirnames[:] = [d for d in dirnames
                       if not _is_reparse(os.path.join(dirpath, d))]
        for filename in filenames:
            if count >= max_entries:
                return total, True
            try:
                total += os.path.getsize(os.path.join(dirpath, filename))
            except OSError:
                continue
            count += 1
    return total, False


def _frame_stems(dir_entries):
    """目录条目里出现过的示例帧主干（小写）。摊平形状下这是「这个主干的示例媒体还在」的唯一证据。

    权重文件不算：`x_image_01.safetensors` 是真权重，名字撞了帧格式而已，不能替它做帧归属。"""
    out = set()
    for entry in dir_entries:
        try:
            if not entry.is_file(follow_symlinks=False) or is_weight_file(entry.name):
                continue
        except OSError:
            continue
        parsed = example_media.parse(entry.name)
        if parsed:
            out.add(parsed[0].casefold())
    return out


def _cleanup_item(item, with_sha=False):
    out = {"path": item["path"], "name": item["name"], "dir": item["dir"],
           "size": item["size"], "model_id": item.get("model_id") or "",
           "version_id": item.get("version_id") or "",
           "type": item.get("type") or ""}
    if with_sha:
        out["sha256"] = item.get("sha256") or ""
    return out


def cleanup_plan(rows, entries, roots, part_files=None, max_rows=MAX_CLEANUP_ROWS,
                 max_orphans=MAX_CLEANUP_ORPHANS):
    """只读清理计划：新鲜哈希判定重复/冲突，扫描模型目录里的孤儿附属文件。

    不计算哈希、不联网、不写盘；没有新鲜索引的文件只计入覆盖率，不参与判定。
    """
    roots = norm_roots(roots)
    if not roots:
        return {"ok": False, "msg": "还没有可用的模型目录", "coverage": {},
                "duplicates": [], "conflicts": [], "orphans": [], "totals": {},
                "warnings": []}
    entries = entries if isinstance(entries, dict) else {}
    warnings = []
    weights, seen = [], set()
    stat_failed = 0
    truncated = False
    source_rows = rows if isinstance(rows, (list, tuple)) else []
    for raw in source_rows:
        if len(weights) >= max_rows:
            truncated = True
            break
        if not isinstance(raw, dict):
            continue
        path = str(raw.get("path") or "")
        if not path or not is_weight_file(path):
            continue
        real = norm_path(path)
        if not within_roots(real, roots) or real in seen:
            continue
        seen.add(real)
        try:
            st = os.stat(real)
        except OSError:
            stat_failed += 1
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        display = os.path.normpath(os.path.abspath(str(path)))
        weights.append({
            "path": display, "name": os.path.basename(display),
            "dir": os.path.dirname(display), "real": real,
            "size": int(st.st_size), "mtime_ns": int(st.st_mtime_ns),
            "mtime": int(st.st_mtime), "sha256": "", "index": "missing",
            "model_id": str(raw.get("modelId") or raw.get("model_id") or ""),
            "version_id": str(raw.get("verId") or raw.get("version_id") or ""),
            "type": str(raw.get("type") or ""),
        })

    indexed = stale = missing = 0
    by_sha = {}
    for item in weights:
        entry = entries.get(item["real"])
        if not isinstance(entry, dict):
            missing += 1
            continue
        sha = str(entry.get("sha256") or "").strip().lower()
        fresh = (int(entry.get("size") or 0) == item["size"]
                 and int(entry.get("mtime") or 0) == item["mtime_ns"]
                 and bool(_SHA_RE.fullmatch(sha)))
        if not fresh:
            stale += 1
            item["index"] = "stale"
            continue
        indexed += 1
        item["index"] = "indexed"
        item["sha256"] = sha
        by_sha.setdefault(sha, []).append(item)

    total = len(weights)
    coverage = {
        "models": total, "indexed": indexed, "stale": stale, "missing": missing,
        "percent": round(indexed * 100.0 / total, 1) if total else None,
    }
    if not indexed and total:
        warnings.append("内容索引里没有与当前文件匹配的新鲜 SHA256；先运行内容索引才能判定重复")
    if stale:
        warnings.append("%d 个文件的索引已过期（size/mtime 变化），未参与判定" % stale)
    if missing:
        warnings.append("%d 个文件未索引，未参与判定" % missing)
    if stat_failed:
        warnings.append("%d 个模型文件无法读取属性，已忽略" % stat_failed)
    if truncated:
        warnings.append("模型行超过 %d 条，只检查了前 %d 条" % (max_rows, max_rows))

    def rank(item):
        return (_depth_under(item["real"], roots), -item["mtime_ns"], len(item["path"]))

    duplicates = []
    for sha, items in by_sha.items():
        if len(items) < 2:
            continue
        ordered = sorted(items, key=rank)
        keep = ordered[0]
        dups = [_cleanup_item(item) for item in ordered[1:]]
        duplicates.append({
            "sha256": sha, "size": keep["size"], "suggest_keep": keep["path"],
            "keep_name": keep["name"], "keep_dir": keep["dir"], "dups": dups,
            "waste": sum(int(item.get("size") or 0) for item in dups),
        })
    duplicates.sort(key=lambda group: (-group["waste"], group["keep_name"].casefold()))

    grouped = {}
    for items in by_sha.values():
        for item in items:
            grouped.setdefault((item["name"].casefold(), item["size"]), []).append(item)
    conflicts = []
    for (name_key, size), items in grouped.items():
        if len({item["sha256"] for item in items}) < 2:
            continue
        conflicts.append({"name": items[0]["name"], "size": size,
                          "items": [_cleanup_item(item, with_sha=True)
                                    for item in sorted(items, key=rank)]})
    conflicts.sort(key=lambda group: (-group["size"], group["name"].casefold()))
    if len(conflicts) > 100:
        conflicts = conflicts[:100]
        warnings.append("同名冲突超过 100 组，只展示前 100 组")

    orphans, orphan_seen = [], set()
    limited = False
    for real_dir in sorted({os.path.dirname(item["real"]) for item in weights}):
        try:
            with os.scandir(real_dir) as scan:
                dir_entries = list(scan)
        except OSError:
            continue
        weight_bases = {os.path.splitext(entry.name)[0].casefold()
                        for entry in dir_entries
                        if entry.is_file(follow_symlinks=False) and is_weight_file(entry.name)}
        # 摊平形状给的额外归属证据：同目录里有 `<主干>_image_NN.jpg` 说明这个主干的示例媒体还在，
        # 此时它的历史 `<主干>.images/` 就是同一个 bundle 的另一半，只回收一半会让序号断掉。
        frame_stems = _frame_stems(dir_entries)
        for entry in dir_entries:
            if len(orphans) >= max_orphans:
                limited = True
                break
            try:
                if entry.is_dir(follow_symlinks=False):
                    if not example_media.is_legacy_images_dir(entry.name) or _is_reparse(entry.path):
                        continue
                    base = entry.name[:-len(example_media.LEGACY_DIR_SUFFIX)]
                    if not base or base.casefold() in weight_bases or base.casefold() in frame_stems:
                        continue
                    size, cut = _dir_size_limited(entry.path)
                    orphans.append({"path": entry.path, "name": entry.name,
                                    "dir": real_dir, "kind": "images",
                                    "suffix": example_media.LEGACY_DIR_SUFFIX,
                                    "size": size, "partial_size": bool(cut)})
                    continue
                if _is_reparse(entry.path) or not entry.is_file(follow_symlinks=False):
                    continue
                frame = example_media.parse(entry.name)
                if frame and not is_weight_file(entry.name):
                    # 摊平后的示例帧（`<主干>_image_NN.jpg` / `<主干>_video_NN.mp4`）与权重同层。
                    # 归得到本目录某个权重时它就是那个模型的附属媒体，绝不是孤儿；归不到的**也**
                    # 不进孤儿清单——改名/归档/搬家中途帧与权重会短暂不同目录，而孤儿行是「可直接
                    # 回收」的入口，误删示例媒体不可恢复；契约 §7 还要求摊平后孤儿数不得上升。
                    # 名字撞了帧格式的真权重（`x_image_01.safetensors`）由上面的 is_weight_file
                    # 保住：它进 weight_bases，走权重那条路，永不被当成帧处理。
                    continue
                lower = entry.name.casefold()
                suffix = next((s for s in sorted(SIDECAR_SUFFIXES, key=len, reverse=True)
                               if lower.endswith(s.casefold())), "")
                if not suffix:
                    continue
                base = entry.name[:-len(suffix)]
                if not base or base.casefold() in weight_bases:
                    continue
                st = entry.stat(follow_symlinks=False)
                orphans.append({"path": entry.path, "name": entry.name,
                                "dir": real_dir, "kind": "sidecar", "suffix": suffix,
                                "size": int(st.st_size),
                                "mtime": int(st.st_mtime)})
            except OSError:
                continue
        if limited:
            break

    for raw in part_files if isinstance(part_files, (list, tuple)) else []:
        path = str(raw.get("path") if isinstance(raw, dict) else raw or "")
        if not path or not path.lower().endswith(".part"):
            continue
        real = norm_path(path)
        if not within_roots(real, roots) or real in orphan_seen or _is_reparse(real):
            continue
        try:
            st = os.stat(real)
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        orphan_seen.add(real)
        orphans.append({"path": os.path.normpath(os.path.abspath(path)),
                        "name": os.path.basename(path), "dir": os.path.dirname(path),
                        "kind": "part", "suffix": ".part", "size": int(st.st_size),
                        "base_exists": os.path.isfile(real[:-5])})
    if limited:
        warnings.append("孤儿文件超过 %d 个，只保留前 %d 个" % (max_orphans, max_orphans))

    orphans.sort(key=lambda row: (row.get("kind") != "part", row.get("kind") != "sidecar",
                                  -int(row.get("size") or 0), row.get("path") or ""))
    totals = {
        "duplicates": len(duplicates),
        "duplicate_files": sum(len(group["dups"]) for group in duplicates),
        "waste_bytes": sum(int(group["waste"]) for group in duplicates),
        "conflicts": len(conflicts),
        "orphans": len(orphans),
        "orphan_bytes": sum(int(row.get("size") or 0) for row in orphans),
        "parts": sum(1 for row in orphans if row.get("kind") == "part"),
    }
    return {"ok": True, "coverage": coverage, "duplicates": duplicates,
            "conflicts": conflicts, "orphans": orphans, "totals": totals,
            "warnings": list(dict.fromkeys(warnings))}
