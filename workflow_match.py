# -*- coding: utf-8 -*-
"""产出媒体 ↔ 工作流库的只读匹配评分。

只做集合比较：节点 class_type 覆盖度（共享节点 / 工作流节点），模型引用名重合仅作
参考与排序，不推断执行关系。低于阈值不返回，最高分并列时全部标记「不确定」。
"""
import os

MIN_SCORE = 0.6
MAX_MATCHES = 10


def _unique(values, limit=200):
    out = []
    for value in values or []:
        text = str(value or "").strip()
        if text and text not in out:
            out.append(text)
            if len(out) >= limit:
                break
    return out


def _model_name(value):
    return os.path.basename(str(value or "").replace("\\", "/").strip()).casefold()


def _models(values):
    out = set()
    for value in values or []:
        name = _model_name(value)
        if name:
            out.add(name)
    return out


def match(media_classes, media_models, workflows, limit=5, min_score=MIN_SCORE):
    """按节点覆盖度给候选工作流打分；工作流行只需 path/title/node_types/models。"""
    media_set = set(_unique(media_classes, 500))
    media_models_set = _models(media_models)
    try:
        limit = max(1, min(MAX_MATCHES, int(limit)))
    except (TypeError, ValueError, OverflowError):
        limit = 5
    try:
        min_score = max(0.0, min(1.0, float(min_score)))
    except (TypeError, ValueError, OverflowError):
        min_score = MIN_SCORE
    out = {"ok": True, "reason": "", "matches": [], "considered": 0,
           "threshold": min_score, "best_score": 0.0, "uncertain": False,
           "tied_total": 0, "media_nodes": len(media_set),
           "media_models": sorted(media_models_set)[:20]}
    if not media_set:
        out["reason"] = "no_metadata"
        return out
    rows = workflows if isinstance(workflows, list) else []
    scored = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        classes = _unique(row.get("node_types"), 5000)
        if not classes:
            continue
        out["considered"] += 1
        wf_set = set(classes)
        shared = sorted(media_set & wf_set)
        if not shared:
            continue
        score = round(len(shared) / float(len(wf_set)), 3)
        if score < min_score:
            continue
        shared_models = sorted(media_models_set & _models(row.get("models")))
        path = str(row.get("path") or "")
        scored.append({
            "path": path,
            "title": str(row.get("title") or os.path.basename(path)),
            "source": str(row.get("source") or ""),
            "mtime": int(row.get("mtime") or 0),
            "score": score,
            "shared": shared[:100],
            "shared_count": len(shared),
            "workflow_nodes": len(wf_set),
            "media_coverage": round(len(shared) / float(len(media_set)), 3),
            "shared_models": shared_models[:20],
            "missing": sorted(wf_set - media_set)[:100],
        })
    if not out["considered"]:
        out["reason"] = "no_workflows"
        return out
    if not scored:
        out["reason"] = "below_threshold"
        return out
    scored.sort(key=lambda item: (-item["score"], -len(item["shared_models"]),
                                  item["title"].casefold(), item["path"].casefold()))
    best = scored[0]["score"]
    tied = [item for item in scored if item["score"] == best]
    out["best_score"] = best
    out["tied_total"] = len(tied)
    out["uncertain"] = len(tied) > 1
    matches = tied[:]
    if len(matches) < limit:
        matches += [item for item in scored if item["score"] != best][:limit - len(matches)]
    matches = matches[:MAX_MATCHES]
    for item in matches:
        item["uncertain"] = out["uncertain"] and item["score"] == best
    out["matches"] = matches
    return out
