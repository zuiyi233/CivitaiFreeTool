# -*- coding: utf-8 -*-
"""ComfyUI 运行前体检：只读目录/接口，不执行自定义节点代码、不安装任何东西。

在线优先用 /object_info 证明节点是否可用；离线退回 ComfyUI-Manager 的
extension-node-map.json，只能证明“已知节点包是否安装”，无法证明的节点标 unknown。
"""
import json
import os
import re
import urllib.parse
import urllib.request

MAX_MANAGER_MAP_BYTES = 64 * 1024 * 1024
MAX_OBJECT_INFO_BYTES = 32 * 1024 * 1024
MAX_NODES = 50000
MAX_UNKNOWN_LIST = 50

# 前端专用节点不会出现在 /object_info 里，不应报成缺失。
FRONTEND_ONLY = {
    "Reroute", "Note", "PrimitiveNode", "MarkdownNote",
}

CORE_MODEL_DIRS = (
    "checkpoints", "loras", "vae", "clip", "clip_vision", "text_encoders",
    "diffusion_models", "unet", "controlnet", "embeddings", "upscale_models",
    "hypernetworks", "gligen", "photomaker", "style_models", "model_patches",
)


def _text(value, limit=4096):
    return str(value or "").strip()[:limit]


def _norm_repo(url):
    s = _text(url, 2000).lower()
    if not s:
        return ""
    s = re.sub(r"^git\+", "", s)
    s = re.sub(r"^git@([^:]+):", r"\1/", s)
    s = re.sub(r"^https?://(?:www\.)?", "", s)
    s = re.sub(r"^ssh://(?:git@)?", "", s)
    s = s.removesuffix(".git").rstrip("/")
    return s


def discover_root(cfg):
    """返回 {root, models_root, source, warnings}；不创建目录。"""
    cfg = cfg or {}
    warnings = []
    explicit = _text(cfg.get("comfyui_root"), 4096)
    if explicit:
        root = os.path.abspath(explicit)
        if os.path.isdir(root):
            models = _text(cfg.get("comfyui_models_root"), 4096)
            if not models or not os.path.isdir(models):
                models = os.path.join(root, "models")
            return {"root": root, "models_root": os.path.abspath(models) if os.path.isdir(models) else "",
                    "source": "setting", "warnings": warnings}
        warnings.append("配置的 ComfyUI 根目录不存在：%s" % explicit)

    models = _text(cfg.get("comfyui_models_root"), 4096)
    if models:
        models_abs = os.path.abspath(models)
        parent = os.path.dirname(models_abs.rstrip("\\/"))
        if os.path.isdir(parent) and (
                os.path.isdir(os.path.join(parent, "custom_nodes"))
                or os.path.isfile(os.path.join(parent, "main.py"))):
            return {"root": parent, "models_root": models_abs, "source": "models-root-parent",
                    "warnings": warnings}
        warnings.append("无法从 comfyui_models_root 推导 ComfyUI 根目录（父目录没有 custom_nodes/main.py）")

    for key in ("models_dirs", "models_dir", "download_dir"):
        value = cfg.get(key)
        values = value if isinstance(value, list) else [value]
        for item in values:
            p = _text(item, 4096)
            if not p:
                continue
            p = os.path.abspath(p)
            if os.path.basename(p).lower() == "models":
                parent = os.path.dirname(p)
                if os.path.isdir(os.path.join(parent, "custom_nodes")):
                    return {"root": parent, "models_root": p, "source": "model-dir",
                            "warnings": warnings}
    warnings.append("未找到 ComfyUI 根目录；请在设置里填写 ComfyUI 根目录或 models 根目录")
    return {"root": "", "models_root": _text(cfg.get("comfyui_models_root"), 4096),
            "source": "", "warnings": warnings}


def load_manager_map(root):
    """读取 ComfyUI-Manager 的 extension-node-map.json。

    返回 {found, path, repos:{repo:{title,url,nodes}}, class_map:{class:[pack]}, warnings}
    """
    empty = {"found": False, "path": "", "repos": {}, "class_map": {}, "warnings": []}
    if not root:
        return empty
    candidates = (
        os.path.join(root, "custom_nodes", "ComfyUI-Manager", "extension-node-map.json"),
        os.path.join(root, "custom_nodes", "comfyui-manager", "extension-node-map.json"),
        os.path.join(root, "custom_nodes", "ComfyUI-Manager", ".extension-node-map.json"),
    )
    path = next((p for p in candidates if os.path.isfile(p)), "")
    if not path:
        empty["warnings"].append("未找到 ComfyUI-Manager 节点映射（extension-node-map.json）")
        return empty
    try:
        if os.path.getsize(path) > MAX_MANAGER_MAP_BYTES:
            empty["warnings"].append("节点映射文件过大，已跳过")
            return empty
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            data = json.load(f)
    except Exception as e:
        empty["warnings"].append("节点映射读取失败：%s" % str(e)[:160])
        return empty
    repos, class_map = {}, {}
    for raw_url, value in (data.items() if isinstance(data, dict) else []):
        if not isinstance(value, list) or not value:
            continue
        nodes = value[0] if isinstance(value[0], list) else []
        meta = value[1] if len(value) > 1 and isinstance(value[1], dict) else {}
        nodes = sorted({_text(n, 200) for n in nodes if _text(n, 200)})[:MAX_NODES]
        if not nodes:
            continue
        url = _text(raw_url, 2000)
        key = _norm_repo(url)
        if not key:
            continue
        title = _text(meta.get("title_aux") or meta.get("title") or key, 300)
        pack = {"title": title, "url": url}
        repos[key] = {"title": title, "url": url, "nodes": nodes}
        for node in nodes:
            class_map.setdefault(node, []).append(pack)
    return {"found": True, "path": path, "repos": repos, "class_map": class_map,
            "warnings": []}


def _git_remote(pack_dir):
    path = os.path.join(pack_dir, ".git", "config")
    try:
        if not os.path.isfile(path) or os.path.getsize(path) > 2 * 1024 * 1024:
            return ""
        current = ""
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line.startswith("[remote "):
                    current = line
                elif current and line.lower().startswith("url ="):
                    return line.split("=", 1)[1].strip()
    except Exception:
        pass
    return ""


def _pyproject(pack_dir):
    path = os.path.join(pack_dir, "pyproject.toml")
    try:
        if not os.path.isfile(path):
            return {}
        import tomllib
        with open(path, "rb") as f:
            data = tomllib.load(f)
        project = data.get("project") if isinstance(data.get("project"), dict) else {}
        urls = project.get("urls") if isinstance(project.get("urls"), dict) else {}
        repo = ""
        for key in ("Repository", "Source", "Homepage", "repository", "source", "homepage"):
            if urls.get(key):
                repo = _text(urls[key], 2000)
                break
        return {"name": _text(project.get("name"), 200), "version": _text(project.get("version"), 100),
                "repo": repo}
    except Exception:
        return {}


def installed_packs(root, manager=None):
    """只读 custom_nodes 目录；不 import 任何包、不执行代码。"""
    custom_dir = os.path.join(root, "custom_nodes") if root else ""
    if not custom_dir or not os.path.isdir(custom_dir):
        return {"dir": custom_dir, "installed": [], "disabled": [], "warnings": []}
    manager = manager or {"repos": {}}
    repos = manager.get("repos") or {}
    installed, disabled, warnings = [], [], []
    try:
        names = sorted(os.listdir(custom_dir))
    except OSError as e:
        return {"dir": custom_dir, "installed": [], "disabled": [],
                "warnings": ["custom_nodes 读取失败：%s" % str(e)[:120]]}
    for name in names:
        if name.startswith(".") or name == "__pycache__":
            continue
        path = os.path.join(custom_dir, name)
        if not os.path.isdir(path):
            continue
        is_disabled = name.lower().endswith(".disabled")
        repo = _git_remote(path)
        meta = _pyproject(path)
        if not repo:
            repo = meta.get("repo") or ""
        key = _norm_repo(repo)
        mapped = repos.get(key) or {}
        title = mapped.get("title") or meta.get("name") or name
        nodes = list(mapped.get("nodes") or [])
        item = {"name": name, "path": path, "title": _text(title, 300),
                "repo": _text(repo or mapped.get("url") or "", 2000),
                "version": meta.get("version") or "", "nodes": nodes}
        if is_disabled:
            disabled.append(item)
        else:
            installed.append(item)
    return {"dir": custom_dir, "installed": installed, "disabled": disabled, "warnings": warnings}


def _site_url(value):
    u = _text(value, 2000)
    if not u:
        return ""
    if "://" not in u:
        u = "http://" + u
    try:
        parsed = urllib.parse.urlsplit(u)
    except ValueError:
        return ""
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return ""
    if parsed.username or parsed.password:
        return ""
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", ""))


def fetch_object_info(url, timeout=2.0):
    """GET /object_info；返回 {ok, classes:set, url, error}。只读、短超时。"""
    base = _site_url(url)
    if not base:
        return {"ok": False, "classes": set(), "url": "", "error": "ComfyUI 地址无效"}
    target = base + "/object_info"
    try:
        req = urllib.request.Request(target, headers={
            "Accept": "application/json",
            "User-Agent": "CivitaiFreeTool/2.8 runtime-check",
        })
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(MAX_OBJECT_INFO_BYTES + 1)
        if len(raw) > MAX_OBJECT_INFO_BYTES:
            return {"ok": False, "classes": set(), "url": base, "error": "object_info 响应过大"}
        data = json.loads(raw.decode("utf-8", "replace"))
        if not isinstance(data, dict):
            return {"ok": False, "classes": set(), "url": base, "error": "object_info 不是对象"}
        return {"ok": True, "classes": set(str(k) for k in data.keys()), "url": base, "error": ""}
    except Exception as e:
        return {"ok": False, "classes": set(), "url": base, "error": str(e)[:160]}


def runtime_status(cfg, refresh=False):
    """ComfyUI 根、custom_nodes、路径与在线节点表摘要。"""
    root_info = discover_root(cfg)
    root = root_info["root"]
    manager = load_manager_map(root)
    packs = installed_packs(root, manager)
    url = _site_url((cfg or {}).get("comfyui_url") or "http://127.0.0.1:8188")
    online = fetch_object_info(url) if url else {"ok": False, "classes": set(), "url": "", "error": "未配置地址"}
    models_root = root_info["models_root"]
    if not models_root and root:
        candidate = os.path.join(root, "models")
        models_root = candidate if os.path.isdir(candidate) else ""
    type_dirs = []
    if models_root and os.path.isdir(models_root):
        try:
            type_dirs = sorted({d for d in os.listdir(models_root)
                                if os.path.isdir(os.path.join(models_root, d))})
        except OSError:
            type_dirs = []
    warnings = list(root_info.get("warnings") or []) + list(manager.get("warnings") or []) + list(packs.get("warnings") or [])
    if not online.get("ok"):
        warnings.append("ComfyUI 未连接，节点可用性只能按已安装节点包推断：%s" % (online.get("error") or "未知原因"))
    installed = packs.get("installed") or []
    available = set()
    for pack in installed:
        available.update(pack.get("nodes") or [])
    if online.get("ok"):
        available = set(online.get("classes") or set())
    return {
        "ok": True,
        "root": root,
        "root_source": root_info.get("source") or "",
        "manager_map": {"found": bool(manager.get("found")), "path": manager.get("path") or "",
                        "packs": len(manager.get("repos") or {})},
        "url": online.get("url") or url,
        "reachable": bool(online.get("ok")),
        "mode": "object_info" if online.get("ok") else ("manager-map" if manager.get("found") else "unknown"),
        "available": sorted(available),
        "custom_nodes": {"dir": packs.get("dir") or "",
                         "installed": len(installed), "disabled": len(packs.get("disabled") or []),
                         "installed_names": [p.get("name") for p in installed][:200]},
        "models_root": models_root,
        "models_root_exists": bool(models_root and os.path.isdir(models_root)),
        "models_root_writable": bool(models_root and os.path.isdir(models_root) and os.access(models_root, os.W_OK)),
        "type_dirs": type_dirs,
        "type_dirs_missing": [d for d in CORE_MODEL_DIRS if d not in type_dirs],
        "warnings": warnings,
        "manager": manager,
        "packs": packs,
    }


def _class_packs(class_type, manager):
    return list((manager.get("class_map") or {}).get(class_type) or [])


def check_workflow(workflow_nodes, status):
    """对比工作流节点类型与 ComfyUI 状态；返回 node 检查与汇总。"""
    manager = status.get("manager") or {"class_map": {}}
    packs = status.get("packs") or {"installed": [], "disabled": []}
    installed_titles = {str(p.get("title") or p.get("name") or "").lower() for p in packs.get("installed") or []}
    installed_repos = {_norm_repo(p.get("repo")) for p in packs.get("installed") or [] if p.get("repo")}
    available = set(status.get("available") or [])
    online = status.get("mode") == "object_info"
    required, ignored = {}, set()
    for node in workflow_nodes or []:
        cls = _text(node.get("type"), 300) if isinstance(node, dict) else ""
        if not cls:
            continue
        if cls in FRONTEND_ONLY:
            ignored.add(cls)
            continue
        required[cls] = required.get(cls, 0) + 1
    missing, unknown = [], []
    for cls, count in required.items():
        if cls in available:
            continue
        owners = _class_packs(cls, manager)
        known_owners = [p for p in owners if _norm_repo(p.get("url"))]
        owner_installed = any(
            (_norm_repo(p.get("url")) in installed_repos) or
            (str(p.get("title") or "").lower() in installed_titles)
            for p in known_owners)
        if known_owners and not owner_installed:
            missing.append({"class_type": cls, "count": count, "packs": [
                {"title": p.get("title") or "", "url": p.get("url") or "", "installed": False}
                for p in known_owners[:5]
            ]})
        elif known_owners and owner_installed and not online:
            # 包安装了但映射里没有这个 class：可能是版本差异/映射过期，不判缺失。
            unknown.append({"class_type": cls, "count": count, "reason": "节点包已安装，但离线映射未列出该节点；连接 ComfyUI 可确认"})
        elif not online:
            unknown.append({"class_type": cls, "count": count, "reason": "离线无法证明是核心节点还是未收录的自定义节点"})
        else:
            missing.append({"class_type": cls, "count": count, "packs": [
                {"title": p.get("title") or "", "url": p.get("url") or "", "installed": False}
                for p in known_owners[:5]
            ]})
    missing.sort(key=lambda x: (-int(x.get("count") or 0), x.get("class_type") or ""))
    unknown.sort(key=lambda x: (-int(x.get("count") or 0), x.get("class_type") or ""))
    return {
        "mode": status.get("mode") or "unknown",
        "required": len(required),
        "available": len(available),
        "missing": missing,
        "unknown": unknown[:MAX_UNKNOWN_LIST],
        "unknown_total": len(unknown),
        "ignored": sorted(ignored),
    }


def workflow_dirs(cfg):
    """标准 ComfyUI 工作流目录；只返回真实存在的目录。"""
    root = discover_root(cfg).get("root") or ""
    candidates = []
    if root:
        candidates.extend([
            os.path.join(root, "user", "default", "workflows"),
            os.path.join(root, "workflows"),
        ])
        parent = os.path.dirname(root)
        candidates.append(os.path.join(parent, "user", "default", "workflows"))
    out, seen = [], set()
    for p in candidates:
        key = os.path.normcase(os.path.abspath(p))
        if key in seen or not os.path.isdir(p):
            continue
        seen.add(key)
        out.append(os.path.abspath(p))
    return out
