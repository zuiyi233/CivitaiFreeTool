# -*- coding: utf-8 -*-
"""浏览器扩展状态的桌面侧存取：九个开关 + 页面归档历史。

浏览器被重置时扩展自己的 storage/IndexedDB 会一起没了，而下载本来就由本机桥执行，
所以权威副本放这里，扩展侧降级为缓存。契约与校验表见 docs/ext-state-contract.md。
只读写软件数据目录里的状态文件，不碰模型与媒体本体。
"""
import datetime
import json
import os
import re

import config

HISTORY_NAME = "ext_archive_history.json"
LEGACY_MIRROR_NAME = "_civitai_archive_history.json"
HISTORY_LIMIT = 2000
HISTORY_APPEND_MAX_ROWS = 500
_ID_TEXT_MAX = 32
_NAME_TEXT_MAX = 300
_PATH_TEXT_MAX = 1000
_COUNT_MAX = 1000000
_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}")

_legacy_import_state = {"done": False, "result": {}}


def history_path():
    return os.path.join(config.APP_DIR, HISTORY_NAME)


# ---- 九个开关（权威值在 user_config.json 的 ext_config 里，钳制由 config 负责） ----

def get_config(cfg):
    """返回已钳制的扩展开关；cfg 是桌面端配置 dict（config.load() 的结果）。"""
    clean, _warnings = config.sanitize_ext_config((cfg or {}).get("ext_config"))
    return clean


def patch_config(cfg, patch):
    """按键合并写回开关，返回 (是否落盘, 合并后的全量配置, 告警)。

    只动 patch 里出现过的键：缺席的键保持桌面当前值，不能被 sanitize 补出来的默认值顶掉。
    """
    clean = get_config(cfg)
    incoming, warnings = config.sanitize_ext_config(patch)
    for key, value in incoming.items():
        if key in (patch or {}):
            clean[key] = value
    target = cfg if cfg is not None else config.load()
    target["ext_config"] = clean
    return bool(config.save(target)), clean, warnings


# ---- 归档历史 ----

def _text(value, limit):
    return str(value if value is not None else "").replace("\x00", "").strip()[:limit]


def _count(value, default=0):
    if isinstance(value, bool):
        return default
    try:
        return max(0, min(_COUNT_MAX, int(value)))
    except (TypeError, ValueError, OverflowError):
        return default


def _now_iso():
    return (datetime.datetime.now(datetime.timezone.utc)
            .strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z")


def _iso_or_now(value):
    text = _text(value, 40)
    return text if _ISO_RE.match(text) else _now_iso()


def record_key(rec):
    return "%s@%s" % (_text((rec or {}).get("modelId"), _ID_TEXT_MAX),
                      _text((rec or {}).get("modelVersionId"), _ID_TEXT_MAX))


def sanitize_record(raw):
    """把一条上报记录收成可信形状；modelId/modelVersionId 缺一即整条丢弃（返回 None）。

    未知字段一律丢掉：扩展可能比桌面端新，不能让它在历史文件里塞任意键。
    """
    if not isinstance(raw, dict):
        return None
    model_id = _text(raw.get("modelId"), _ID_TEXT_MAX)
    version_id = _text(raw.get("modelVersionId"), _ID_TEXT_MAX)
    if not model_id or not version_id:
        return None
    return {
        "modelId": model_id,
        "modelVersionId": version_id,
        "modelName": _text(raw.get("modelName"), _NAME_TEXT_MAX),
        "modelVer": _text(raw.get("modelVer"), _NAME_TEXT_MAX),
        "dirName": _text(raw.get("dirName"), _PATH_TEXT_MAX),
        "destDir": _text(raw.get("destDir"), _PATH_TEXT_MAX),
        "archiveTime": _iso_or_now(raw.get("archiveTime")),
        "modelFile": _text(raw.get("modelFile"), _PATH_TEXT_MAX),
        "commentCount": _count(raw.get("commentCount")),
        "imgCount": _count(raw.get("imgCount")),
        "picCount": _count(raw.get("picCount")),
        "videoCount": _count(raw.get("videoCount")),
        "hasModelFile": raw.get("hasModelFile") is True,
    }


def merge_records(existing, incoming, limit=HISTORY_LIMIT):
    """按 modelId@modelVersionId 合并，同键新 archiveTime 胜（ISO 串字典序即时间序）。

    语义与扩展侧 lib/history.js 的 importJson(merge=true) 逐字对齐，两端不跑出第二套判据。
    """
    by_key = {}
    for row in (existing or []):
        rec = sanitize_record(row)
        if rec:
            by_key[record_key(rec)] = rec
    changed = 0
    for row in (incoming or []):
        rec = sanitize_record(row)
        if not rec:
            continue
        key = record_key(rec)
        previous = by_key.get(key)
        if previous is None or str(rec["archiveTime"]) >= str(previous["archiveTime"]):
            if previous != rec:
                changed += 1
            by_key[key] = rec
    rows = sorted(by_key.values(), key=lambda r: str(r.get("archiveTime") or ""), reverse=True)
    ceiling = _count(limit, HISTORY_LIMIT) or HISTORY_LIMIT
    return rows[:max(1, min(ceiling, HISTORY_LIMIT))], changed


def load_history():
    return config._load_json_list(history_path())


def save_history(rows):
    return bool(config._save_json_atomic(history_path(), list(rows or [])))


def _read_legacy_mirror(roots):
    """在归档根里找旧镜像（那份只写不读的历史），返回 (记录列表, 命中路径)。"""
    for root in [r for r in (roots or []) if r]:
        path = os.path.join(str(root), LEGACY_MIRROR_NAME)
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(data, list):
            return data, path
    return [], ""


def ensure_history(roots=None):
    """桌面历史文件还没建立、而归档根里留着旧镜像时，一次性把存量救回来。

    每个进程只试一次；判据用「文件不存在」而不是「内容为空」，
    免得用户清空历史后被镜像里的旧内容静默盖回来。
    """
    if _legacy_import_state["done"]:
        return _legacy_import_state["result"]
    result = {"imported": 0, "source": ""}
    try:
        if not os.path.isfile(history_path()):
            mirror, source = _read_legacy_mirror(roots)
            if mirror:
                merged, changed = merge_records([], mirror)
                if merged and save_history(merged):
                    result = {"imported": changed, "source": source}
    except Exception as e:
        result["error"] = str(e)[:120]
    _legacy_import_state["done"] = True
    _legacy_import_state["result"] = result
    return result


def append_records(rows, roots=None):
    """幂等追加历史记录，返回 {ok, total, changed, imported}。"""
    legacy = ensure_history(roots)
    incoming = (rows if isinstance(rows, list) else [rows])[:HISTORY_APPEND_MAX_ROWS]
    current = load_history()
    merged, changed = merge_records(current, incoming)
    if not changed:
        return {"ok": True, "total": len(current), "changed": 0, "imported": legacy["imported"]}
    if not save_history(merged):
        return {"ok": False, "total": len(current), "changed": 0, "msg": "归档历史写入失败",
                "imported": legacy["imported"]}
    return {"ok": True, "total": len(merged), "changed": changed, "imported": legacy["imported"]}


def get_history(limit=500, roots=None):
    legacy = ensure_history(roots)
    try:
        wanted = int(limit)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("limit 必须是整数")
    if isinstance(limit, bool) or wanted < 0 or wanted > HISTORY_LIMIT:
        raise ValueError("limit 超出范围（0..%d）" % HISTORY_LIMIT)
    rows = load_history()
    return {"total": len(rows), "imported": legacy["imported"],
            "records": [] if wanted == 0 else rows[:wanted]}


def reset_state_for_tests():
    """清空「一次性导入只发生一次」的进程内标记，供测试隔离用。"""
    _legacy_import_state["done"] = False
    _legacy_import_state["result"] = {}
