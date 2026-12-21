# -*- coding: utf-8 -*-
"""下载失败诊断：把失败历史归类成可行动的原因与建议；只读，不重试、不改任务。

错误文本先脱敏再返回：URL 去掉凭据/查询串/片段，本机绝对路径替换为 <本地路径>，
常见的 token/API Key 参数隐去。分析结果不包含 dest_dir/file_path/model_url。
"""
import os
import re
import urllib.parse

MAX_ANALYZE = 500
DEFAULT_LIMIT = 100
MAX_RETURN = 200
MAX_ERROR = 300

CATEGORIES = {
    "sha_mismatch": {
        "label": "SHA256 不一致",
        "cause": "文件内容与 C 站记录的哈希不一致：可能是源站哈希问题、下载不完整或文件被替换。",
        "suggestion": "先核对文件与来源；不要直接重试覆盖，必要时重新下载到新位置并对比哈希。",
        "retryable": False,
    },
    "restricted": {
        "label": "下载受限",
        "cause": "Early Access、需要购买，或当前账号无权下载。",
        "suggestion": "到 C 站页面确认权限/购买状态；可加入待办，等免费或权限变化后再试。",
        "retryable": False,
    },
    "disk": {
        "label": "磁盘空间不足",
        "cause": "目标磁盘没有足够空间写入。",
        "suggestion": "清理磁盘或更换下载目录后再试；确认空间前不要重复下载。",
        "retryable": False,
    },
    "rename_failed": {
        "label": "改名失败",
        "cause": "文件已下载完，但目标文件名被占用、只读或权限不足。",
        "suggestion": "关闭占用程序、检查只读与目录权限后重试。",
        "retryable": False,
    },
    "http_401": {
        "label": "需要登录或 Key 失效",
        "cause": "请求缺少有效凭据，或 API Key 已失效。",
        "suggestion": "检查设置里的 API Key 与账号登录状态后重试。",
        "retryable": False,
    },
    "http_403": {
        "label": "无权限或被拒绝",
        "cause": "账号无权限、地区限制或请求被拦截。",
        "suggestion": "确认账号权限与 C 站限制；不要反复重试。",
        "retryable": False,
    },
    "http_404": {
        "label": "资源不存在",
        "cause": "模型或版本已被删除、隐藏，或链接已失效。",
        "suggestion": "确认模型/版本仍存在；链接失效时重新从页面获取。",
        "retryable": False,
    },
    "http_429": {
        "label": "请求过多",
        "cause": "短时间内请求超过 C 站限流。",
        "suggestion": "等待一段时间再重试；避免同时发起大量下载。",
        "retryable": True,
    },
    "http_5xx": {
        "label": "服务端错误",
        "cause": "C 站服务端返回 5xx，通常是临时故障。",
        "suggestion": "稍后重试；持续失败时查看 C 站状态。",
        "retryable": True,
    },
    "http_other": {
        "label": "其他 HTTP 错误",
        "cause": "服务端返回了未归类的 HTTP 状态码。",
        "suggestion": "根据状态码核对地址与权限；稍后重试。",
        "retryable": "unknown",
    },
    "network": {
        "label": "网络中断或超时",
        "cause": "连接被掐断、超时、SSL/DNS 失败或代理不稳定。",
        "suggestion": "检查代理与网络后重试；下载器已有自动重试，连续失败再人工处理。",
        "retryable": True,
    },
    "unknown": {
        "label": "未识别",
        "cause": "错误文本无法对应到已知原因。",
        "suggestion": "查看原始错误摘要，必要时到日志里核对；不要盲目重试。",
        "retryable": "unknown",
    },
}

_HTTP_RE = re.compile(r"\bHTTP\s*(\d{3})\b", re.I)
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
_WIN_PATH_RE = re.compile(r"(?<![\w])[A-Za-z]:[\\/][^\s\"'<>]*")
_UNC_RE = re.compile(r"\\\\[^\s\"'<>]+")
_POSIX_PATH_RE = re.compile(r"(^|[\s(\"'=])/(?:[^/\s\"'<>]+/)+[^/\s\"'<>]*")
_SENSITIVE_RE = re.compile(r"(?i)\b(token|api[_-]?key|key|authorization|cookie)=([^&\s]+)")
_BEARER_RE = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]+")
_NETWORK_KEYS = (
    "网络中断", "连接", "断流", "超时", "timeout", "timed out", "connection",
    "ssl", "dns", "remote end closed", "incompleteread", "urlerror", "socket",
    "connectionreset", "连接被", "自动重试", "网络错误",
)


def _text(value, limit=MAX_ERROR):
    return str(value or "").replace("\x00", "").strip()[:limit]


def _clean_url(match):
    raw = match.group(0)
    try:
        parsed = urllib.parse.urlsplit(raw)
    except ValueError:
        return "<链接>"
    if not parsed.hostname:
        return "<链接>"
    port = ""
    try:
        if parsed.port:
            port = ":" + str(parsed.port)
    except ValueError:
        port = ""
    return "%s://%s%s%s" % (parsed.scheme, parsed.hostname, port, parsed.path or "")


def sanitize_error(text, limit=MAX_ERROR):
    """去掉 URL 凭据/查询串/片段、本机绝对路径与常见密钥参数，再截断。"""
    out = _text(text, 8192)
    out = _URL_RE.sub(_clean_url, out)
    out = _WIN_PATH_RE.sub("<本地路径>", out)
    out = _UNC_RE.sub("<本地路径>", out)
    out = _POSIX_PATH_RE.sub(lambda m: m.group(1) + "<本地路径>", out)
    out = _SENSITIVE_RE.sub(lambda m: m.group(1) + "=<已隐去>", out)
    out = _BEARER_RE.sub(lambda m: m.group(1) + " <已隐去>", out)
    return out[:limit]


def classify(error, verification_status=""):
    """按优先级归类；返回 CATEGORIES 的键。"""
    text = str(error or "")
    lowered = text.lower()
    status = str(verification_status or "").strip().lower()
    if status == "mismatch" or "sha256 校验失败" in lowered or "sha256 mismatch" in lowered:
        return "sha_mismatch"
    if any(key in lowered for key in (
            "early access", "暂不可下载", "需要购买", "需付费", "未解锁", "付费/未解锁",
            "restricted", "not available for download")):
        return "restricted"
    if any(key in lowered for key in (
            "no space left", "磁盘空间不足", "not enough space", "errno 28", "空间不足")):
        return "disk"
    if "改名失败" in text or ("rename" in lowered and "failed" in lowered):
        return "rename_failed"
    match = _HTTP_RE.search(text)
    if match:
        code = int(match.group(1))
        if code == 401:
            return "http_401"
        if code == 403:
            return "http_403"
        if code in (404, 410):
            return "http_404"
        if code == 429:
            return "http_429"
        if 500 <= code <= 599:
            return "http_5xx"
        return "http_other"
    if any(key in lowered for key in _NETWORK_KEYS):
        return "network"
    return "unknown"


def task_meta(status, error="", verification_status=""):
    """任务/历史行共用的错误分类字段；只有失败行带类别，取消行可直接重试。"""
    state = str(status or "").strip().lower()
    if state == "canceled":
        return {"error_category": "", "error_label": "", "retryable": True}
    if state != "error":
        return {"error_category": "", "error_label": "", "retryable": False}
    category = classify(error, verification_status)
    meta = CATEGORIES.get(category, CATEGORIES["unknown"])
    return {
        "error_category": category,
        "error_label": str(meta.get("label") or category),
        "retryable": meta.get("retryable") is True,
    }


def _timestamp(row):
    for key in ("finished_at", "updated_at", "created_at"):
        try:
            value = float(row.get(key) or 0)
        except (TypeError, ValueError):
            value = 0
        if value:
            return value
    return 0


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return 0


def analyze(rows, limit=DEFAULT_LIMIT):
    """只读汇总失败历史；不访问网络、不修改行、不返回本地路径或 URL。"""
    failures = []
    ignored = 0
    for row in rows if isinstance(rows, (list, tuple)) else []:
        if not isinstance(row, dict):
            ignored += 1
            continue
        if str(row.get("status") or "").strip().lower() != "error":
            ignored += 1
            continue
        failures.append(row)
    failures.sort(key=lambda row: (_timestamp(row), str(row.get("id") or "")), reverse=True)
    total_failures = len(failures)
    truncated_analysis = total_failures > MAX_ANALYZE
    selected = failures[:MAX_ANALYZE]
    try:
        limit = max(1, min(MAX_RETURN, int(limit)))
    except (TypeError, ValueError):
        limit = DEFAULT_LIMIT
    summary = {key: 0 for key in CATEGORIES}
    items = []
    for row in selected:
        category = classify(row.get("error"), row.get("verification_status"))
        info = CATEGORIES[category]
        summary[category] += 1
        filename = os.path.basename(_text(row.get("filename"), 500).replace("\\", "/"))
        item = {
            "id": _text(row.get("id"), 120),
            "filename": filename,
            "model_id": _text(row.get("model_id"), 40),
            "version_id": _text(row.get("version_id"), 40),
            "model_name": _text(row.get("modelName") or row.get("model_name"), 300),
            "version_name": _text(row.get("versionName") or row.get("version_name"), 300),
            "size": _int(row.get("total") or row.get("downloaded")),
            "finished_at": int(_timestamp(row)),
            "verification_status": _text(row.get("verification_status"), 40),
            "category": category,
            "label": info["label"],
            "cause": info["cause"],
            "suggestion": info["suggestion"],
            "retryable": info["retryable"],
            "error": sanitize_error(row.get("error")),
        }
        items.append(item)
    returned = items[:limit]
    warnings = []
    if truncated_analysis:
        warnings.append("失败记录超过 %d 条，本次只分析最近 %d 条" % (MAX_ANALYZE, MAX_ANALYZE))
    if len(returned) < len(items):
        warnings.append("共 %d 条失败记录，本次只返回最近 %d 条" % (len(items), len(returned)))
    if summary["unknown"]:
        warnings.append("有 %d 条失败无法归类，请看原始错误摘要" % summary["unknown"])
    return {
        "ok": True,
        "failures": returned,
        "summary": summary,
        "totals": {
            "failures": total_failures,
            "analyzed": len(selected),
            "returned": len(returned),
            "ignored": ignored,
            "truncated": bool(total_failures > len(returned)),
        },
        "truncated": truncated_analysis or len(returned) < len(selected),
        "warnings": warnings,
    }
