# -*- coding: utf-8 -*-
"""自动化规则：事件 → 受控动作（补全 / 归档 / 通知 / 移动）。不执行任意脚本。

规则文件放应用数据目录；事件由 webui 在下载完成等节点触发。动作仍复用既有链路：
enrich 走模型工具箱（只补侧车）、archive 走归档清单（可恢复）、notify 只写审计，
move_to 必须落在模型根内且只由确认后的手动运行执行。
"""
import json
import os
import shutil
import time

VERSION = 1
EVENTS = ("download.completed", "download.failed", "scan.finished", "trial.done", "move.done")
ACTIONS = ("enrich", "archive", "notify", "move_to")
WHEN_KEYS = ("name_contains", "path_contains", "base", "type", "min_size_gb",
             "author", "tag", "hash", "min_free_gb")
MAX_RULES = 100
MAX_AUDIT = 500


def _text(value, limit=300):
    return str(value or "").strip()[:limit]


def validate(data):
    """返回 (rules, errors)；未知键/未知事件/未知动作整份拒绝。"""
    if not isinstance(data, dict):
        return [], ["规则文件必须是 JSON 对象"]
    if data.get("version") != VERSION:
        return [], ["version 应为 %d" % VERSION]
    raw = data.get("rules")
    if not isinstance(raw, list):
        return [], ["rules 必须是数组"]
    rules, errors = [], []
    for index, item in enumerate(raw[:MAX_RULES]):
        where = "第 %d 条规则" % (index + 1)
        if not isinstance(item, dict):
            errors.append(where + "不是对象")
            continue
        extra = set(item) - {"name", "on", "when", "then", "enabled"}
        if extra:
            errors.append(where + "有未知键：" + ", ".join(sorted(extra)))
            continue
        event = _text(item.get("on"), 40)
        if event not in EVENTS:
            errors.append(where + "的事件不受支持：%s" % (event or "空"))
            continue
        when = item.get("when")
        if not isinstance(when, dict) or set(when) - set(WHEN_KEYS):
            errors.append(where + "的条件无效")
            continue
        then = item.get("then")
        if not isinstance(then, dict):
            errors.append(where + "的动作无效")
            continue
        action = _text(then.get("action"), 40)
        if action not in ACTIONS:
            errors.append(where + "的动作无效：%s" % (action or "空"))
            continue
        if set(then) - {"action", "message", "path"}:
            errors.append(where + "的动作有未知键")
            continue
        target = _text(then.get("path"), 1000)
        if action == "move_to" and not target:
            errors.append(where + "的 move_to 缺少目标目录")
            continue
        for key in ("min_size_gb", "min_free_gb"):
            if key in when:
                try:
                    when[key] = max(0.0, float(when[key]))
                except (TypeError, ValueError, OverflowError):
                    errors.append(where + "的 %s 不是数字" % key)
                    continue
        rules.append({
            "name": _text(item.get("name"), 120) or ("规则 %d" % (index + 1)),
            "on": event, "when": dict(when),
            "then": {"action": action, "message": _text(then.get("message"), 500),
                     "path": target},
            "enabled": item.get("enabled") is not False,
        })
    return rules, errors


def _free_gb(path):
    try:
        target = os.path.abspath(str(path or ""))
        while target and not os.path.exists(target):
            parent = os.path.dirname(target)
            if parent == target:
                break
            target = parent
        if not target or not os.path.exists(target):
            return None
        return shutil.disk_usage(target).free / 1024 ** 3
    except (OSError, ValueError, TypeError):
        return None


def _row_author(row, info):
    author = row.get("author") or info.get("creator") or ""
    if isinstance(author, dict):
        author = author.get("username") or author.get("name") or ""
    return str(author or "")


def _row_tags(row, info):
    values = []
    for key in ("tags", "trainedWords", "trained_words", "trigger_words"):
        raw = info.get(key) if key not in ("tags",) else (info.get(key) or row.get(key))
        if isinstance(raw, list):
            values.extend(str(item) for item in raw if item)
        elif raw:
            values.extend(part for part in str(raw).replace("，", ",").split(",") if part.strip())
    return [item.strip() for item in values if str(item).strip()]


def _row_hashes(row, info):
    values = []
    for key in ("sha256", "original_sha256", "hash"):
        value = row.get(key) or info.get(key)
        if isinstance(value, dict):
            values.extend(str(item) for item in value.values() if item)
        elif value:
            values.append(str(value))
    return values


def matches(row, when, free_gb=None):
    row = row if isinstance(row, dict) else {}
    when = when if isinstance(when, dict) else {}
    name = str(row.get("name") or "")
    path = str(row.get("path") or "")
    info = row.get("info") if isinstance(row.get("info"), dict) else {}
    if when.get("name_contains") and _text(when["name_contains"]).casefold() not in name.casefold():
        return False
    if when.get("path_contains") and _text(when["path_contains"]).casefold() not in path.casefold():
        return False
    if when.get("base"):
        base = str(row.get("base") or info.get("baseModel") or "")
        if _text(when["base"]).casefold() not in base.casefold():
            return False
    if when.get("type"):
        type_ = str(row.get("type_filter") or row.get("type") or info.get("type") or "")
        if _text(when["type"]).casefold() not in type_.casefold():
            return False
    if when.get("author"):
        if _text(when["author"]).casefold() not in _row_author(row, info).casefold():
            return False
    if when.get("tag"):
        wanted = _text(when["tag"]).casefold()
        if not any(wanted in tag.casefold() for tag in _row_tags(row, info)):
            return False
    if when.get("hash"):
        wanted = _text(when["hash"]).casefold()
        hashes = [item.casefold() for item in _row_hashes(row, info)]
        if not any(wanted in item or item.startswith(wanted) for item in hashes):
            return False
    if when.get("min_size_gb") is not None:
        try:
            size = int(row.get("size") or 0)
        except (TypeError, ValueError, OverflowError):
            size = 0
        if size < float(when["min_size_gb"]) * 1024 ** 3:
            return False
    if when.get("min_free_gb") is not None:
        free = _free_gb(path) if free_gb is None else free_gb
        if free is None or free < float(when["min_free_gb"]):
            return False
    return True


def plan(data, event, row):
    """规则干跑：按数组顺序命中第一条就停；不执行。"""
    rules, errors = validate(data)
    if errors:
        return {"ok": False, "errors": errors, "actions": []}
    actions = []
    for rule in rules:
        if not rule["enabled"] or rule["on"] != event:
            continue
        if not matches(row, rule["when"]):
            continue
        actions.append({"rule": rule["name"], "event": event,
                        "action": rule["then"]["action"],
                        "message": rule["then"]["message"],
                        "path": str(row.get("path") or ""),
                        "target": rule["then"].get("path", "")})
        break
    return {"ok": True, "actions": actions, "errors": []}


def load(path):
    try:
        if not os.path.isfile(path):
            return {"version": VERSION, "rules": []}
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {"version": VERSION, "rules": []}
    except (OSError, ValueError):
        return {"version": VERSION, "rules": []}


def save(path, data):
    rules, errors = validate(data)
    if errors:
        return {"ok": False, "errors": errors}
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        json.dump({"version": VERSION, "rules": rules}, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return {"ok": True, "count": len(rules)}


def export(data):
    rules, errors = validate(data)
    if errors:
        return {"ok": False, "errors": errors}
    return {"ok": True, "count": len(rules),
            "text": json.dumps({"version": VERSION, "rules": rules},
                               ensure_ascii=False, indent=2)}


def import_text(text):
    try:
        data = json.loads(text if isinstance(text, str) else json.dumps(text))
    except (TypeError, ValueError):
        return {"ok": False, "errors": ["规则不是合法 JSON"]}
    rules, errors = validate(data)
    if errors:
        return {"ok": False, "errors": errors}
    return {"ok": True, "count": len(rules), "rules": rules,
            "data": {"version": VERSION, "rules": rules}}


def audit(path, entry):
    try:
        rows = []
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as fh:
                rows = json.load(fh)
        rows.append({"time": int(time.time()), **entry})
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="") as fh:
            json.dump(rows[-MAX_AUDIT:], fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except (OSError, ValueError, TypeError):
        pass


def notifications(rows, limit=50):
    items = [row for row in (rows or []) if isinstance(row, dict)
             and str(row.get("action") or "") == "notify"]
    return items[:max(1, int(limit or 50))]
