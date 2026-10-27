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
MAX_REQUIREMENTS_BYTES = 2 * 1024 * 1024
MAX_REQUIREMENTS = 50
MAX_LOG_BYTES = 512 * 1024
MAX_LOG_ERRORS = 20
MAX_CONFLICTS = 20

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
        deps = project.get("dependencies")
        deps = [_text(d, 200) for d in deps if _text(d, 200)] if isinstance(deps, list) else []
        return {"name": _text(project.get("name"), 200), "version": _text(project.get("version"), 100),
                "repo": repo, "dependencies": deps[:MAX_REQUIREMENTS]}
    except Exception:
        return {}


def _git_commit(pack_dir):
    """只读 .git/HEAD 取短提交；不调用 git 命令。"""
    try:
        git_dir = os.path.join(pack_dir, ".git")
        head_path = os.path.join(git_dir, "HEAD")
        if not os.path.isfile(head_path):
            return ""
        with open(head_path, "r", encoding="utf-8", errors="replace") as f:
            head = f.read(300).strip()
        value = ""
        if head.startswith("ref:"):
            ref = head.split(":", 1)[1].strip()
            if not ref.startswith("refs/"):
                return ""
            ref_path = os.path.normpath(os.path.join(git_dir, ref))
            if not ref_path.startswith(os.path.normpath(git_dir) + os.sep):
                return ""
            if os.path.isfile(ref_path):
                with open(ref_path, "r", encoding="utf-8", errors="replace") as f:
                    value = f.read(80).strip()
            else:
                packed = os.path.join(git_dir, "packed-refs")
                if os.path.isfile(packed):
                    with open(packed, "r", encoding="utf-8", errors="replace") as f:
                        for line in f:
                            parts = line.strip().split()
                            if len(parts) == 2 and parts[1] == ref:
                                value = parts[0]
                                break
        else:
            value = head
        return value[:12] if re.fullmatch(r"[0-9a-fA-F]{7,40}", value or "") else ""
    except Exception:
        return ""


def _requirements(pack_dir, pyproject=None):
    """读取 requirements.txt 与 pyproject 的 base dependencies。

    只返回“包声明了什么”，不代表 ComfyUI 的 Python 环境真的装了。
    """
    items, sources, warnings = [], [], []

    def add(value):
        text = _text(value, 200)
        if not text or text.startswith(("#", "-", "git+", "http:", "https:")):
            return
        text = text.split("#", 1)[0].strip()
        if not text:
            return
        if text not in items:
            items.append(text)

    req = os.path.join(pack_dir, "requirements.txt")
    try:
        if os.path.isfile(req):
            sources.append("requirements.txt")
            if os.path.getsize(req) > MAX_REQUIREMENTS_BYTES:
                warnings.append("requirements.txt 过大，已跳过")
            else:
                with open(req, "r", encoding="utf-8", errors="replace") as f:
                    for line in f:
                        if len(items) >= MAX_REQUIREMENTS:
                            warnings.append("依赖声明超过 %d 条，已截断" % MAX_REQUIREMENTS)
                            break
                        add(line.strip())
    except Exception as e:
        warnings.append("requirements.txt 读取失败：%s" % str(e)[:120])
    for dep in (pyproject or {}).get("dependencies") or []:
        if len(items) >= MAX_REQUIREMENTS:
            break
        add(dep)
    if (pyproject or {}).get("dependencies"):
        sources.append("pyproject.toml")
    return {"items": items[:MAX_REQUIREMENTS], "sources": sources, "warnings": warnings}


def _pack_requirements_status(items):
    return "declared" if items else "unknown"


def _log_candidates(root):
    return [os.path.join(root, name) for name in (
        "comfyui.log", "ComfyUI.log",
        os.path.join("user", "comfyui.log"),
        os.path.join("user", "default", "comfyui.log"),
        os.path.join("logs", "comfyui.log"),
    )]


def read_log_errors(root):
    """只读 ComfyUI 日志尾部，提取 import/加载失败；找不到日志如实返回。"""
    result = {"found": False, "path": "", "errors": [], "warnings": [], "scanned_bytes": 0}
    if not root:
        result["warnings"].append("未配置 ComfyUI 根目录，无法读取加载日志")
        return result
    existing = [p for p in _log_candidates(root) if os.path.isfile(p)]
    if not existing:
        result["warnings"].append("未找到 ComfyUI 日志（comfyui.log）；加载失败原因只能按节点包清单推断")
        return result
    try:
        path = max(existing, key=lambda p: os.path.getmtime(p))
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > MAX_LOG_BYTES:
                f.seek(-MAX_LOG_BYTES, os.SEEK_END)
            raw = f.read(MAX_LOG_BYTES)
        text = raw.decode("utf-8", "replace")
        text = re.sub(r"\x1b\[[0-9;]*m", "", text)          # 去 ANSI 颜色
        lines = text.splitlines()
        seen = set()
        last_hit = -10
        for i, line in enumerate(lines):
            low = line.lower()
            if not any(key in low for key in ("import failed", "modulenotfounderror",
                                              "importerror", "cannot import")):
                continue
            # 同一个 traceback 的相邻行（IMPORT FAILED + ModuleNotFoundError）算一条
            if result["errors"] and i - last_hit <= 2:
                continue
            last_hit = i
            context = " ".join(x.strip() for x in lines[i:i + 3] if x.strip())
            context = _text(context, 600)
            pack = ""
            m = re.search(r"custom_nodes[\\/]+([^\\/\s:]+)", context, re.I)
            if m:
                pack = m.group(1).removesuffix(".disabled")
            reason = _text(context, 500)
            key = (pack, reason[:160])
            if key in seen:
                continue
            seen.add(key)
            result["errors"].append({"pack": pack, "line": _text(line, 300), "reason": reason})
            if len(result["errors"]) >= MAX_LOG_ERRORS:
                break
        result["found"] = True
        result["path"] = os.path.abspath(path)
        result["scanned_bytes"] = len(raw)
    except Exception as e:
        result["warnings"].append("ComfyUI 日志读取失败：%s" % str(e)[:120])
    return result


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
        req = _requirements(path, meta)
        if req.get("warnings"):
            warnings.extend("%s：%s" % (name, w) for w in req["warnings"])
        item = {"name": name, "path": path, "title": _text(title, 300),
                "repo": _text(repo or mapped.get("url") or "", 2000),
                "version": meta.get("version") or "", "commit": _git_commit(path),
                "requirements": req.get("items") or [],
                "requirements_sources": req.get("sources") or [],
                "requirements_status": _pack_requirements_status(req.get("items")),
                "nodes": nodes}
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


def _pack_key(pack):
    return (_norm_repo((pack or {}).get("repo") or (pack or {}).get("url") or "")
            or _text((pack or {}).get("title") or (pack or {}).get("name") or "", 300).lower())


def _find_pack(pack, candidates):
    key = _pack_key(pack)
    names = {
        _text((pack or {}).get("title") or "", 300).lower(),
        _text((pack or {}).get("name") or "", 300).lower(),
    }
    names.discard("")
    for p in candidates or []:
        if key and _pack_key(p) == key:
            return p
        p_names = {
            _text(p.get("title") or "", 300).lower(),
            _text(p.get("name") or "", 300).lower(),
        }
        if names & p_names:
            return p
    return None


def pack_drift(current_packs, baseline_packs, baseline_at=0):
    """已装节点包基线对比：只比较本地字段，不联网、不猜原因。"""
    def index(packs):
        out = {}
        for pack in packs if isinstance(packs, (list, tuple)) else []:
            if not isinstance(pack, dict):
                continue
            key = _pack_key(pack) or _text(pack.get("name") or pack.get("title"), 300).lower()
            if key:
                out.setdefault(key, pack)
        return out

    current = index(current_packs)
    baseline = index(baseline_packs)
    added, removed, commit_changed, disabled_changed = [], [], [], []
    requirements_changed, version_changed = [], []
    for key, now in current.items():
        before = baseline.get(key)
        row = {"key": key, "title": _text(now.get("title") or now.get("name"), 300),
               "repo": _text(now.get("repo"), 2000)}
        if before is None:
            added.append(row)
            continue
        old_commit = _text(before.get("commit"), 40)
        new_commit = _text(now.get("commit"), 40)
        if old_commit and new_commit and old_commit != new_commit:
            commit_changed.append({**row, "from": old_commit, "to": new_commit})
        old_ver = _text(before.get("version"), 100)
        new_ver = _text(now.get("version"), 100)
        if old_ver and new_ver and old_ver != new_ver:
            version_changed.append({**row, "from": old_ver, "to": new_ver})
        if bool(before.get("disabled")) != bool(now.get("disabled")):
            disabled_changed.append({**row, "from": bool(before.get("disabled")),
                                     "to": bool(now.get("disabled"))})
        old_req = _text(before.get("requirements_status"), 40) or "unknown"
        new_req = _text(now.get("requirements_status"), 40) or "unknown"
        if old_req != new_req:
            requirements_changed.append({**row, "from": old_req, "to": new_req})
    for key, before in baseline.items():
        if key not in current:
            removed.append({"key": key,
                            "title": _text(before.get("title") or before.get("name"), 300),
                            "repo": _text(before.get("repo"), 2000)})
    total = sum(len(x) for x in (added, removed, commit_changed, disabled_changed,
                                 requirements_changed, version_changed))
    return {"baseline_at": int(baseline_at or 0),
            "baseline_count": len(baseline), "current_count": len(current),
            "changed": total, "added": added, "removed": removed,
            "commit_changed": commit_changed, "version_changed": version_changed,
            "disabled_changed": disabled_changed,
            "requirements_changed": requirements_changed}


def _pack_row(pack, disabled=False):
    req = list(pack.get("requirements") or [])
    return {
        "name": _text(pack.get("name"), 200),
        "title": _text(pack.get("title") or pack.get("name"), 300),
        "repo": _text(pack.get("repo"), 2000),
        "version": _text(pack.get("version"), 100),
        "commit": _text(pack.get("commit"), 40),
        "disabled": bool(disabled),
        "nodes_count": len(pack.get("nodes") or []),
        "requirements": req[:MAX_REQUIREMENTS],
        "requirements_status": _pack_requirements_status(req),
        "path": _text(pack.get("path"), 4096),
    }


def _install_hint(owner):
    url = _site_url((owner or {}).get("url") or "")
    if not url:
        return "在 ComfyUI-Manager 中搜索并安装该节点包；本机映射未提供仓库地址"
    name = re.sub(r"[^A-Za-z0-9._-]+", "-",
                  urllib.parse.urlsplit(url).path.rstrip("/").split("/")[-1].removesuffix(".git")).strip("- ")
    name = _text(name, 100) or "pack"
    return ("git clone %s <ComfyUI>/custom_nodes/%s ；按仓库说明安装依赖后重启 ComfyUI"
            % (url, name))


def node_environment(cfg, workflow_nodes=None, status=None):
    """节点包环境诊断：只读 custom_nodes/Manager 映射/日志，不 import、不安装、不执行。"""
    status = status or runtime_status(cfg)
    manager = status.get("manager") or {}
    class_map = manager.get("class_map") or {}
    packs_info = status.get("packs") or {}
    # Manager 本身不是工作流节点包，别把它的 requirements 混进节点安装计划。
    manager_names = {"comfyui-manager", "comfyui-manager.disabled"}
    installed = [p for p in (packs_info.get("installed") or [])
                 if str(p.get("name") or "").lower() not in manager_names]
    disabled = [p for p in (packs_info.get("disabled") or [])
                if str(p.get("name") or "").lower() not in manager_names]
    all_packs = installed + disabled
    root = status.get("root") or ""

    required = {}
    for node in workflow_nodes or []:
        cls = _text(node.get("type"), 300) if isinstance(node, dict) else ""
        if cls and cls not in FRONTEND_ONLY:
            required[cls] = required.get(cls, 0) + 1

    node_check = check_workflow(workflow_nodes or [], status)
    missing, missing_packs, disabled_classes = [], {}, []
    for entry in node_check.get("missing") or []:
        cls = entry.get("class_type") or ""
        count = int(entry.get("count") or 0)
        owners = _class_packs(cls, manager)
        installed_owners, disabled_owners = [], []
        for owner in owners:
            found = _find_pack(owner, all_packs)
            if not found:
                continue
            if any(_pack_key(found) == _pack_key(d) for d in disabled):
                disabled_owners.append(found)
            else:
                installed_owners.append(found)
        if disabled_owners and not installed_owners:
            disabled_classes.append({
                "class_type": cls, "count": count,
                "packs": [_pack_row(p, True) for p in disabled_owners[:5]],
                "reason": "节点包已安装但被禁用；启用或移除 .disabled 后重启 ComfyUI",
            })
            continue
        if installed_owners:
            missing.append({
                "class_type": cls, "count": count,
                "packs": [_pack_row(p) for p in installed_owners[:5]],
                "reason": "节点包已安装，但当前版本不提供该节点；检查版本或重启 ComfyUI",
            })
            continue
        missing.append({
            "class_type": cls, "count": count,
            "packs": [{"title": _text(p.get("title"), 300), "url": _text(p.get("url"), 2000),
                       "installed": False} for p in owners[:5]],
            "reason": "在线节点表没有该节点" if status.get("mode") == "object_info"
                      else "离线无法证明，但 Manager 映射显示来源包未安装",
        })
        for owner in owners[:5]:
            key = _pack_key(owner)
            if not key:
                continue
            rec = missing_packs.setdefault(key, {
                "title": _text(owner.get("title"), 300),
                "repo": _site_url(owner.get("url")) or _text(owner.get("url"), 2000),
                "classes": [], "required_by": 0,
                "requirements": [], "requirements_status": "unknown",
                "install_hint": _install_hint(owner),
            })
            if cls not in rec["classes"]:
                rec["classes"].append(cls)
            rec["required_by"] += count

    conflict_classes = list(required.keys()) if required else list(class_map.keys())[:500]
    conflicts = []
    for cls in conflict_classes:
        owners = _class_packs(cls, manager)
        uniq, seen = [], set()
        for owner in owners:
            key = _pack_key(owner)
            if key and key not in seen:
                seen.add(key)
                uniq.append({"title": _text(owner.get("title"), 300),
                             "repo": _site_url(owner.get("url")) or _text(owner.get("url"), 2000)})
        if len(uniq) > 1:
            conflicts.append({"class_type": cls, "packs": uniq[:5]})
        if len(conflicts) >= MAX_CONFLICTS:
            break

    logs = read_log_errors(root)
    for err in logs.get("errors") or []:
        found = (_find_pack({"name": err.get("pack") or ""}, all_packs)
                 or _find_pack({"title": err.get("pack") or ""}, all_packs))
        if found:
            err["pack_title"] = _text(found.get("title"), 300)

    rows = [_pack_row(p, False) for p in installed[:200]] + \
           [_pack_row(p, True) for p in disabled[:200]]
    warnings = list(status.get("warnings") or []) + list(logs.get("warnings") or [])
    if any(r.get("requirements") for r in rows):
        warnings.append("依赖声明只代表节点包声明了什么；未读取 ComfyUI 的 Python 环境，无法确认 pip 是否已安装")
    missing_list = sorted(missing, key=lambda x: (-int(x.get("count") or 0), x.get("class_type") or ""))
    missing_pack_list = sorted(missing_packs.values(), key=lambda x: (-int(x.get("required_by") or 0),
                                                                      x.get("title") or ""))
    return {
        "coverage": {
            "mode": status.get("mode") or "unknown",
            "root": root,
            "online": bool(status.get("reachable")),
            "manager_map": bool((status.get("manager_map") or {}).get("found")),
            "log": logs.get("path") or "",
            "log_found": bool(logs.get("found")),
        },
        "summary": {
            "installed": len(installed), "disabled": len(disabled),
            "missing_packs": len(missing_pack_list), "missing_classes": len(missing_list),
            "disabled_classes": len(disabled_classes),
            "unknown_classes": int(node_check.get("unknown_total") or 0),
            "conflicts": len(conflicts), "load_errors": len(logs.get("errors") or []),
        },
        "packs": rows,
        "missing_packs": missing_pack_list,
        "missing": missing_list,
        "disabled_classes": disabled_classes,
        "conflicts": conflicts,
        "load_errors": logs.get("errors") or [],
        "unknown": node_check.get("unknown") or [],
        "warnings": warnings,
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
