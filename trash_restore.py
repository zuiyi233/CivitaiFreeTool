# -*- coding: utf-8 -*-
"""系统回收站还原：直接读 Windows `$Recycle.Bin` 的 `$I` 元数据。

不依赖 Shell COM（实测在无交互会话里枚举回收站会挂起）：`$I` 文件记录原路径与
大小，`$R` 是同目录的数据文件。只处理目标所在盘的回收站，还原前确认原位置为空。
"""
import os
import shutil
import struct
import sys
import urllib.parse

MAX_PATHS = 50
MAX_INDEX_SCAN = 5000


def available():
    if os.name == "nt":
        return True
    return sys.platform.startswith("linux") or sys.platform == "darwin"


def _parse_index(path):
    try:
        with open(path, "rb") as fh:
            data = fh.read(4096)
    except OSError:
        return ""
    if len(data) < 28:
        return ""
    version = struct.unpack("<Q", data[0:8])[0]
    if version not in (1, 2):
        return ""
    name_len = struct.unpack("<I", data[24:28])[0]
    if name_len <= 0 or name_len > 2048:
        return ""
    raw = data[28:28 + name_len * 2]
    try:
        value = raw.decode("utf-16le", "ignore").rstrip("\x00")
    except UnicodeDecodeError:
        return ""
    return value


def _linux_trash_root():
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(
        os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "Trash")


def _parse_trashinfo(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read(64 * 1024)
    except OSError:
        return ""
    for line in text.splitlines():
        if line.startswith("Path="):
            return os.path.abspath(urllib.parse.unquote(line[5:].strip()))
    return ""


def _find_linux_index(target):
    root = _linux_trash_root()
    info = os.path.join(root, "info")
    files = os.path.join(root, "files")
    if not os.path.isdir(info) or not os.path.isdir(files):
        return "", ""
    wanted = os.path.normcase(os.path.abspath(target))
    try:
        names = os.listdir(info)
    except OSError:
        return "", ""
    for name in names:
        if not name.endswith(".trashinfo"):
            continue
        index_path = os.path.join(info, name)
        if os.path.normcase(_parse_trashinfo(index_path)) != wanted:
            continue
        data_path = os.path.join(files, name[:-len(".trashinfo")])
        if os.path.isfile(data_path) or os.path.isdir(data_path):
            return index_path, data_path
    return "", ""


def _find_macos_index(target):
    """macOS 的 ~/.Trash 不保留原路径，只能按文件名找回；同名多项需用户手动处理。"""
    trash = os.path.join(os.path.expanduser("~"), ".Trash")
    candidate = os.path.join(trash, os.path.basename(os.path.abspath(target)))
    if os.path.isfile(candidate) or os.path.isdir(candidate):
        return "", candidate
    return "", ""


def _find_index(target):
    if sys.platform == "darwin":
        return _find_macos_index(target)
    if os.name != "nt":
        return _find_linux_index(target)
    drive = os.path.splitdrive(target)[0]
    if not drive:
        return "", ""
    root = os.path.join(drive + os.sep, "$Recycle.Bin")
    if not os.path.isdir(root):
        return "", ""
    wanted = os.path.normcase(os.path.abspath(target))
    try:
        sids = [entry.path for entry in os.scandir(root) if entry.is_dir()]
    except OSError:
        return "", ""
    entries = []
    for sid_dir in sids:
        try:
            names = os.listdir(sid_dir)
        except OSError:
            continue
        for name in names:
            if not name.startswith("$I"):
                continue
            index_path = os.path.join(sid_dir, name)
            try:
                entries.append((os.path.getmtime(index_path), index_path, sid_dir, name))
            except OSError:
                continue
    # 最近删除的项优先；大回收站只读最近 MAX_INDEX_SCAN 个索引，旧项留给系统回收站界面。
    entries.sort(reverse=True)
    for _mtime, index_path, sid_dir, name in entries[:MAX_INDEX_SCAN]:
        if os.path.normcase(os.path.abspath(_parse_index(index_path))) != wanted:
            continue
        data_path = os.path.join(sid_dir, "$R" + name[2:])
        if os.path.isfile(data_path) or os.path.isdir(data_path):
            return index_path, data_path
    return "", ""


def restore(paths):
    targets = [str(path) for path in (paths or []) if str(path or "").strip()]
    targets = list(dict.fromkeys(targets))[:MAX_PATHS]
    if not targets:
        return {"ok": False, "msg": "没有可还原的路径", "restored": [], "failed": []}
    if not available():
        return {"ok": False, "msg": "当前平台不支持系统回收站还原",
                "restored": [], "failed": targets}
    restored, failed, reasons = [], [], []
    for path in targets:
        if os.path.lexists(path):
            failed.append(path)
            reasons.append("%s：原位置已有同名文件，未覆盖" % os.path.basename(path))
            continue
        index_path, data_path = _find_index(path)
        if not data_path:
            failed.append(path)
            reasons.append("%s：回收站里没有找到对应项" % os.path.basename(path))
            continue
        try:
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            shutil.move(data_path, path)
            try:
                os.unlink(index_path)
            except OSError:
                pass
        except OSError as exc:
            failed.append(path)
            reasons.append("%s：%s" % (os.path.basename(path), str(exc)[:120]))
            continue
        restored.append(path)
    if not restored:
        return {"ok": False, "msg": "；".join(reasons[:5]) or "回收站还原失败",
                "restored": [], "failed": failed or targets}
    return {"ok": True, "msg": "已从系统回收站还原 %d 项" % len(restored),
            "restored": restored, "failed": failed}
