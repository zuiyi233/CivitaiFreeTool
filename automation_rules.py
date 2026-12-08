# -*- coding: utf-8 -*-
"""自动化规则：事件 → 受控动作（补全 / 归档 / 通知）。不执行任意脚本。

规则文件放应用数据目录；事件由 webui 在下载完成等节点触发。动作仍复用既有链路：
enrich 走模型工具箱（只补侧车）、archive 走归档清单（可恢复）、notify 只写审计。
"""
import json
import os
import time

VERSION = 1
EVENTS = ("download.completed", "scan.finished")
ACTIONS = ("enrich", "archive", "notify")
WHEN_KEYS = ("name_contains", "path_contains", "base", "type", "min_size_gb")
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
        if set(then) - {"action", "message"}:
            errors.append(where + "的动作有未知键")
            continue
        if "min_size_gb" in when:
            try:
                when["min_size_gb"] = max(0.0, float(when["min_size_gb"]))
            except (TypeError, ValueError, OverflowError):
                errors.append(where + "的 min_size_gb 不是数字")
                continue
        rules.append({
            "name": _text(item.get("name"), 120) or ("规则 %d" % (index + 1)),
            "on": event, "when": dict(when),
            "then": {"action": action, "message": _text(then.get("message"), 500)},
            "enabled": item.get("enabled") is not False,
        })
    return rules, errors


def matches(row, when):
    row = row if isinstance(row, dict) else {}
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
    if when.get("min_size_gb") is not None:
        try:
            size = int(row.get("size") or 0)
        except (TypeError, ValueError, OverflowError):
            size = 0
        if size < float(when["min_size_gb"]) * 1024 ** 3:
            return False
    return True


def plan(data, event, row):
    """规则干跑：返回命中动作，不执行。"""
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
                        "path": str(row.get("path") or "")})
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
    with open(path, "w", encoding="utf-8", newline="") as fh:
        json.dump({"version": VERSION, "rules": rules}, fh, ensure_ascii=False, indent=2)
    return {"ok": True, "count": len(rules)}


def audit(path, entry):
    try:
        rows = []
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as fh:
                rows = json.load(fh)
        rows.append({"time": int(time.time()), **entry})
        with open(path, "w", encoding="utf-8", newline="") as fh:
            json.dump(rows[-MAX_AUDIT:], fh, ensure_ascii=False, indent=1)
    except (OSError, ValueError, TypeError):
        pass
