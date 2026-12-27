# -*- coding: utf-8 -*-
"""模型管理核心：扫描、哈希、整理（改名/分类移动）、清理、更新检查、HTML 图例"""
import hashlib
import html as html_mod
import json
import os
import re
import shutil
import threading
import time

import model_routing as _routing

MODEL_EXTS = {".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".onnx"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
INFO_EXTS = {".json", ".txt", ".yaml", ".yml", ".md", ".html"}

# 附属文件（随模型改名/移动）统一列表
# 注意 "_评论.txt" 是完整后缀而不是扩展名：下载收尾把它写成 "<主干>_评论.txt"，
# 只列 ".txt" 覆盖不到，改名/整理后评论会留在旧名前缀下。
_SIDE_EXTS = (
    "_评论.txt",
    ".info.json", ".civitai.info", ".cft.json", ".json", ".txt", ".yaml", ".yml", ".md", ".html",
    ".preview.png", ".preview.jpg", ".preview.jpeg", ".preview.webp", ".preview.gif",
    ".cover.jpg", ".cover.png", ".cover.jpeg", ".cover.webp",
    ".example.png", ".example.jpg", ".example.jpeg", ".example.webp", ".example.gif",
) + tuple(sorted(IMAGE_EXTS))

# 已知 C 站类型白名单：⚠️ 唯一事实源是 model_routing（分流决策层），这里只是它的派生视图。
# 曾经这份表自带 16 项、comfyui 目录只覆盖 6 个 key，缺 UNet/TextEncoder/CLIPVision/Upscaler/
# ComfyWorkflows/Detection/VisionLanguage/CLIP/LLM —— 而 webui.mm_restore_organize 会用
# set(ENV_DIRS["comfyui"].values()) 反推「标准目录」，把不在集合里的顶层目录当非标准，
# 于是分流刚写进 diffusion_models 的 FLUX 权重会被「误整理恢复」搬回 checkpoints。派生之后
# 「分流落点」与「整理侧认的标准目录」逐键一致，两条链路不可能再对打。
KNOWN_TYPES = set(_routing.KNOWN_MODEL_TYPES)

# 环境 → 类型目录映射（WebUI/Forge 与 ComfyUI 目录名不同）
ENV_DIRS = {
    # WebUI/Forge 的目录名与 ComfyUI 不同（Lora / Stable-diffusion / …），不是分流落点，独立维护。
    "webui": {
        "LORA": "Lora", "LoRA": "Lora", "LoCon": "Lora", "DoRA": "Lora",
        "Checkpoint": "Stable-diffusion",
        "VAE": "VAE",
        "TextualInversion": "embeddings", "Embedding": "embeddings",
        "ControlNet": "ControlNet", "Controlnet": "ControlNet",
        "Hypernetwork": "hypernetworks",
    },
    # ⚠️ 派生自 model_routing.MODEL_TYPE_TO_FOLDER，不要在这里手加/删条目：
    #    分流把模型写到哪，这张表就得把同一个目录认成「标准目录」，否则整理流程会把它搬走。
    "comfyui": dict(_routing.COMFYUI_TYPE_DIRS),
}

# C 站 tags → 分类文件夹（第二级，在 <类型>/<baseModel>/ 之下）；无匹配 tags 的模型保持原位
TAGS_DIRS = [
    (["pose", "posing", "poses", "姿势"], "Pose"),
    (["style", "stylized", "art style", "风格"], "Style"),
    (["character", "characters", "角色"], "Character"),
    (["anime", "manga", "动漫"], "Anime"),
    (["clothing", "outfit", "costume", "服装"], "Clothing"),
    (["concept", "概念"], "Concept"),
    (["background", "backgrounds", "背景"], "Backgrounds"),
    (["celebrity", "real person", "真人"], "Celebrity"),
    (["furry", "兽人"], "Furry"),
    (["mecha", "robot", "机甲"], "Mecha"),
    (["scenery", "landscape", "风景"], "Scenery"),
    (["object", "item", "物件"], "Object"),
    (["3d", "render", "3d渲染"], "3D"),
    (["game", "游戏"], "Game"),
    (["illustration", "artwork", "插画"], "Illustration"),
]

# 旧「整理模型」的兜底目录表：只在 ENV_DIRS 查不到该类型时才生效（mode=civitai，用户显式发起的搬运）。
# 与分流的关系（互不触发，方向相反但都不越界）：
# · 只有分流不分流的类型才会落到这张表（AestheticGradient/Poses/Wildcards/Workflows/Other/MotionModule
#   → Aesthetic/Poses/Wildcards/Workflows/Other/Motion），它们在 model_routing 里全是 NON_MODEL_TYPES，
#   分流一律返回 folder=None，不会往这些目录写任何东西；
# · 反过来，分流会落的核心 key（diffusion_models/text_encoders/clip_vision/…）都能在
#   ENV_DIRS["comfyui"] 查到，轮不到这张兜底表；
# · Checkpoint 在这里是 "Stable-diffusion"（WebUI 时代的默认根目录名），只有 env 未设置时才用得到；
#   env=comfyui 时 ENV_DIRS 先命中 checkpoints，不会再落到这里。
# 调用方：只被 organize_model 的 tdir 兜底分支引用（BASE_DIRS 已确认无任何调用方，作为死代码删除）。
TYPE_DIRS = {

    "Checkpoint": "Stable-diffusion",
    "TextualInversion": "embeddings",
    "Hypernetwork": "Hypernetwork",
    "AestheticGradient": "Aesthetic",
    "LORA": "Lora",
    "LoRA": "Lora",
    "Controlnet": "Controlnet",
    "ControlNet": "Controlnet",
    "Poses": "Poses",
    "Wildcards": "Wildcards",
    "Workflows": "Workflows",
    "Other": "Other",
    "MotionModule": "Motion",
}


def sanitize_filename(name):
    name = re.sub(r'[\\/:*?"<>|]', "_", name or "")
    name = name.strip().strip(".")
    return name[:180] or "model"


def choose_body_file(files):
    """info.files[]（本地 .civitai.info / .info.json 里的列表）→ 代表「模型本体」的那一项，没有则 None。

    Civitai 对**附件**也打 primary（Config / Archive / Workflow / Training Data 都可能带 primary），
    所以旧写法「primary 且 type != Negative 就是本体」是错的：改名/整理会拿 readme.json 或 flow.json
    的名字去命名一个 .safetensors 权重（civitai_api.pick_file 修过的同一类缺陷，但这里读的是本地
    info 文件、不经 pick_file，那次修复覆盖不到）。
    分层挑选，判定语义与 civitai_api 同源（model_routing.is_weight_file_type）：
      ① primary 的权重类型文件 → ② 任意权重类型文件（Model / Pruned Model / Diffusion Model / UNet）；
    一个权重类型都没有时**退回原逻辑**：③ primary 且 type != "Negative" → ④ files[0]
    （历史 info 常缺 type 或不写类型，退回旧行为才不会突然选不出名字）。
    """
    items = [f for f in (files or []) if isinstance(f, dict)]
    if not items:
        return None
    for f in items:
        if f.get("primary") and _routing.is_weight_file_type(f):
            return f
    for f in items:
        if _routing.is_weight_file_type(f):
            return f
    for f in items:
        if f.get("primary") and f.get("type") != "Negative":
            return f
    return items[0]


def body_file_name(files):
    """choose_body_file 的 name 字段（拿不到返回 ""），供改名/整理算目标文件名用。"""
    chosen = choose_body_file(files)
    return (chosen.get("name") or "").strip() if chosen else ""


# 模型名清理规则：修掉会破坏 ComfyUI / WebUI 提示词解析的符号
# （ComfyUI 把逗号当提示词分隔符，"a, b" 会被切成两个 lora 名 → 找不到模型报错）
_CLEAN_RULES = {
    "comma": (",，", " "),      # 英文/中文逗号 → 空格
    "paren": ("()（）[]【】{}", " "),  # 各类括号 → 空格（直接删会把前后词粘在一起）
    "dash": ("-_", " "),        # 横线/下划线 → 空格
}


def clean_model_name(name, rules=None):
    """按规则清理模型名中的特殊符号（幂等）。

    rules：字符串（逗号分隔，如 "comma,paren"）或列表；None/空 = 原样返回。
    清理后若为空则回退原值，避免把名字清没。"""
    if not name:
        return name or ""
    if isinstance(rules, str):
        rules = [r.strip().lower() for r in rules.split(",") if r.strip()]
    applied = [r for r in (rules or []) if r in _CLEAN_RULES]
    if not applied:
        return name
    out = name
    for r in applied:
        chars, repl = _CLEAN_RULES[r]
        for ch in chars:
            out = out.replace(ch, repl)
    out = re.sub(r"\s{2,}", " ", out).strip(" .-_")
    return out or name


def find_cover(model_path):
    """Prefer explicit local covers, then local gallery images (never video)."""
    base, _ = os.path.splitext(model_path)
    for suffix in ('.cover.png','.cover.jpg','.cover.jpeg','.cover.webp',
                   '.preview.png','.preview.jpg','.preview.jpeg','.preview.webp','.preview.gif',
                   '.jpg','.png','.jpeg','.webp','.gif','.bmp'):
        candidate=base+suffix
        if os.path.isfile(candidate):return candidate
    gallery=base+'.images'
    if os.path.isdir(gallery):
        try:
            files=sorted(os.listdir(gallery),key=lambda name:(not name.lower().startswith('image_cover.'),name.lower()))
            for name in files:
                candidate=os.path.join(gallery,name)
                if os.path.splitext(name)[1].lower() in IMAGE_EXTS and os.path.isfile(candidate):return candidate
        except OSError:pass
    return None


def rename_model_bundle(model_path, destination):
    """Rename/move model, all recognized sidecars, flat example frames and .images as one bundle.

    Same-volume uses os.rename; cross-volume falls back to shutil.move (copy + delete) and
    rolls back with the same mechanism. 存储中心的跨盘迁移走这条路径。"""
    src_base = os.path.splitext(model_path)[0]
    dst_base = os.path.splitext(destination)[0]
    pairs = [(model_path, destination)] + [(src_base + suffix, dst_base + suffix)
             for suffix in _SIDE_EXTS + (".images",) if os.path.lexists(src_base + suffix)]
    # 摊平后的示例帧（`<主干>_image_NN.*` / `<主干>_video_NN.*`）与权重同窝、不在任何子目录里，
    # 上面那串「主干+后缀」拼不出它们：不收进来，改名会把示例图丢在旧名上，序号配对随之断掉。
    # include_legacy=False：老形状是 `<主干>.images` 整目录，上面已经按 sidecar 一起搬过了，
    # 这里再碰一遍会对同一个文件排两次改名（第一次成功后第二次的源路径已不存在）。
    import example_media
    src_stem = os.path.basename(src_base)
    dst_stem = os.path.basename(dst_base)
    dst_dir = os.path.dirname(os.path.abspath(destination))
    for fp, kind, idx in example_media.collect(model_path, include_legacy=False):
        ext = os.path.splitext(fp)[1]
        if idx >= 0:
            new = os.path.join(dst_dir, example_media.frame_name(dst_stem, kind, idx + 1, ext))
        else:
            new = os.path.join(dst_dir, os.path.basename(fp).replace(src_stem, dst_stem, 1))
        if not os.path.lexists(new):
            pairs.append((fp, new))
    # 社区 Gallery 产物（`<主干>_gallery.json` / `<主干>_gallery_NNN.*`）跟着模型改名。
    import gallery_archive
    for fp, suffix in gallery_archive.collect_sidecars(model_path):
        new = dst_base + suffix
        if not os.path.lexists(new):
            pairs.append((fp, new))
    if any(os.path.lexists(dst) for src, dst in pairs):
        return False, ["目标存在同名模型或附属文件/图片文件夹，未改名"]
    try:
        same_volume = (os.path.splitdrive(os.path.abspath(model_path))[0].casefold()
                       == os.path.splitdrive(os.path.abspath(destination))[0].casefold())
    except (OSError, ValueError):
        same_volume = True

    def move(src, dst):
        if same_volume:
            os.rename(src, dst)
        else:
            shutil.move(src, dst)

    changed = []
    try:
        for src, dst in pairs:
            if os.path.lexists(dst):
                raise FileExistsError("目标已存在: " + os.path.basename(dst))
            move(src, dst)
            changed.append((src, dst))
    except OSError as error:
        failed = []
        for src, dst in reversed(changed):
            try:
                if not os.path.lexists(src):
                    move(dst, src)
                else:
                    failed.append(src)
            except OSError:
                failed.append(src)
        return False, [("改名失败，部分文件未能回退，请检查原目录: " if failed else "改名失败，已回退全部文件: ") + str(error)]
    return True, ["已重命名: %s -> %s" % (os.path.basename(model_path), os.path.basename(destination))]


def rename_to_civitai(model_path, meta, dry_run=False, log_cb=None, clean_rules=None, include_version=False):
    """同目录下把模型重命名为 C 站文件名（本体文件名，见 choose_body_file；回退模型名），
    并同步改名附属文件（info/json/预览图/示例图/txt 等），返回 (新路径, 消息列表)。
    不移动目录，避免破坏 SD 的模型文件夹结构。"""
    msgs = []
    if not isinstance(meta, dict) or not meta:
        return model_path, ["无元数据，跳过: %s" % os.path.basename(model_path)]
    files = meta.get("files") or []
    # 优先 C 站模型名（meta.name，如 "Koikatsu Style"），本体文件名兜底
    # （files 名常是 @xxx 原始下载名，与本地名相同导致"重命名"无意义）
    new_base = (meta.get("name") or "").strip()
    if not new_base and files and isinstance(files[0], dict):
        new_base = body_file_name(files)
        if not new_base:
            new_base = (files[0].get("name") or "").strip()
    if not new_base:
        return model_path, ["无法确定 C 站文件名，跳过: %s" % os.path.basename(model_path)]
    new_base = sanitize_filename(new_base)
    # 按设置清理特殊符号（逗号/括号等，防 ComfyUI 提示词解析把逗号当分隔符导致找不到 lora）
    new_base = clean_model_name(new_base, clean_rules) or new_base

    src_base, ext = os.path.splitext(model_path)
    # 去掉 C 站文件名里可能重复的扩展名
    if new_base.lower().endswith(ext.lower()):
        new_base = new_base[: -len(ext)]
    import model_naming
    new_base = model_naming.append_version(new_base,model_naming.version_name(meta),include_version)
    dst_base = os.path.join(os.path.dirname(model_path), new_base)
    dst = dst_base + ext
    if os.path.normpath(dst) == os.path.normpath(model_path):
        return model_path, ["已是 C 站文件名: %s" % os.path.basename(model_path)]
    if os.path.exists(dst):
        return model_path, ["目标已存在，跳过: %s" % new_base + ext]
    if any(os.path.lexists(dst_base + se) for se in _SIDE_EXTS + (".images",) if os.path.lexists(src_base + se)):
        return model_path, ["目标存在同名附属文件/图片文件夹，未改名"]
    if dry_run:
        return dst, ["将重命名: %s -> %s" % (os.path.basename(model_path), new_base + ext)]

    ok, msgs = rename_model_bundle(model_path, dst)
    return (dst if ok else model_path), msgs


def scan_models(root, progress_cb=None):
    """递归扫描模型目录，返回文件信息列表"""
    root = os.path.normpath(root) if root else root
    results = []
    if not root or not os.path.isdir(root):
        return results
    for dirpath, dirnames, filenames in os.walk(root, onerror=lambda e: None):
        # onerror: 忽略无权限/被占用等无法访问的子目录，避免中断整个扫描
        # 跳过图片缓存目录（<模型名>.images/，里面只有图片没有模型）
        dirnames[:] = [d for d in dirnames if not d.lower().endswith(".images")]
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in filenames:
            if os.path.splitext(fn)[1].lower() in MODEL_EXTS:
                full = os.path.join(dirpath, fn)
                try:
                    st = os.stat(full)
                except OSError:
                    continue
                results.append({
                    "path": full,
                    "rel": os.path.relpath(full, root),
                    "name": fn,
                    "size": st.st_size,
                    "mtime": st.st_mtime,
                })
                if progress_cb:
                    progress_cb(len(results))
    return results


def compute_sha256(path, progress_cb=None, cancel_ev=None):
    """计算文件 SHA256，进度回调 (已读字节, 总字节)"""
    h = hashlib.sha256()
    size = os.path.getsize(path)
    read = 0
    with open(path, "rb") as f:
        while True:
            if cancel_ev is not None and cancel_ev.is_set():
                return None
            b = f.read(1024 * 1024)
            if not b:
                break
            h.update(b)
            read += len(b)
            if progress_cb:
                progress_cb(read, size)
    return h.hexdigest()


def find_info_file(model_path):
    """查找模型同目录下的元数据文件，优先级：
    <名>.info.json / <名>.civitai.info / civitai.info / <名>.json（sd 扁平结构）"""
    base, _ = os.path.splitext(model_path)
    d = os.path.dirname(model_path)
    for cand in (base + ".info.json", base + ".civitai.info",
                 os.path.join(d, "civitai.info")):
        if os.path.exists(cand):
            return cand
    # sd 扁平结构 <名>.json：仅当内容含 model_id/version_id 时认定
    sd = base + ".json"
    if os.path.exists(sd):
        try:
            with open(sd, "r", encoding="utf-8") as f:
                d2 = json.load(f)
            if isinstance(d2, dict) and ("model_id" in d2 or "version_id" in d2):
                return sd
        except Exception:
            pass
    return None


def _tags_category(tags):
    """tags（C 站标签列表）→ 分类文件夹名；无匹配返回 None"""
    if not tags:
        return None
    hay = " ".join(str(t).lower() for t in tags)
    for kws, folder in TAGS_DIRS:
        if any(kw in hay for kw in kws):
            return folder
    return None


def _log_move(entry):
    """移动日志（时间/源/目标），供「恢复误整理」回退使用"""
    try:
        import config as _cfg
        log_path = os.path.join(_cfg.APP_DIR, "organize_log.json")
        logs = []
        if os.path.exists(log_path):
            try:
                with open(log_path, "r", encoding="utf-8") as f:
                    logs = json.load(f)
            except Exception:
                logs = []
        logs.append(entry)
        with open(log_path, "w", encoding="utf-8", newline="") as f:
            json.dump(logs, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def _is_inside(child, parent):
    """child 是否在 parent 之下或等于 parent（路径守卫）"""
    try:
        common = os.path.commonpath([os.path.normpath(child), os.path.normpath(parent)])
        return common == os.path.normpath(parent)
    except ValueError:
        return False


def organize_model(model_path, models_root, dry_run=True, log_cb=None, rules=None,
                   env="", mode="manual"):
    """整理单个模型。
    mode=manual：不自动移动（返回原位，由前端逐个弹窗选择目标文件夹）。
    mode=rules：自定义规则（关键词→文件夹）命中才移动；未命中保持原位。
    mode=civitai：C 站 tags 自动分类——<类型目录>/<baseModel>/<tags分类>，
        仅处理已知类型；无匹配 tags 保持原位；baseModel 用 C 站原名（光辉/noob/anima 等）。
    返回 (new_path, messages)"""
    msgs = []
    info_path = find_info_file(model_path)
    meta = {}
    if info_path:
        try:
            with open(info_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
        except Exception:
            meta = {}
    model_name = (meta.get("name") or "").strip()
    model_type = (meta.get("type") or meta.get("model_type") or "").strip()
    base_model = (meta.get("baseModel") or meta.get("base_model") or "").strip()
    tags = meta.get("tags") or []
    version_name = ""
    files = meta.get("files") or []
    if files and isinstance(files[0], dict):
        # 目标文件名只认「模型本体」文件：Civitai 的 primary 会给 Config/Archive/Workflow 也打上，
        # 旧写法会把附件名（readme.json / pack.zip）当成本体名，整理时连权重一起改成那个名字。
        version_name = body_file_name(files)

    new_name = sanitize_filename(version_name) if version_name else os.path.basename(model_path)
    if not new_name.lower().endswith(os.path.splitext(model_path)[1].lower()):
        new_name += os.path.splitext(model_path)[1].lower()

    # ---- 手动模式：不自动移动 ----
    if mode == "manual":
        msgs.append("手动模式：请在界面上选择目标文件夹")
        return model_path, msgs

    # ---- 自定义规则模式 ----
    if mode == "rules":
        dest_dir = None
        if rules:
            hay = " ".join([model_name, os.path.basename(model_path)] +
                           [str(t) for t in tags]).lower()
            for rule in rules:
                folder = (rule.get("folder") or "").strip()
                kws = [k.strip().lower() for k in (rule.get("keywords") or []) if k and k.strip()]
                if not folder or not kws:
                    continue
                if any(kw in hay for kw in kws):
                    dest_dir = os.path.join(models_root, sanitize_filename(folder))
                    msgs.append("规则匹配「%s」" % folder)
                    break
        if dest_dir is None:
            msgs.append("无规则匹配，保持原位")
            return model_path, msgs
    else:
        # ---- C 站 tags 自动分类（mode=civitai）----
        # 未知类型一律不动
        if model_type not in KNOWN_TYPES:
            msgs.append("未知类型「%s」，不动" % (model_type or "无 info"))
            return model_path, msgs
        # 类型目录：按环境映射；无环境映射时退回旧 TYPE_DIRS
        env_map = ENV_DIRS.get(env) or {}
        tdir = env_map.get(model_type) or TYPE_DIRS.get(model_type) or ""
        if not tdir:
            msgs.append("类型「%s」无目录映射，不动" % model_type)
            return model_path, msgs
        # 第一级：baseModel 原名（光辉/noob/anima…）；无 base 信息只到类型层
        parts = [tdir]
        if base_model and base_model.lower() not in ("other", "unknown", ""):
            parts.append(sanitize_filename(base_model))
        # 第二级：tags 分类；无匹配 tags 保持原位（不丢 Other、不建 Other 目录）
        cat = _tags_category(tags)
        if not cat:
            msgs.append("无匹配 tags，保持原位: %s" % os.path.basename(model_path))
            return model_path, msgs
        parts.append(cat)
        dest_dir = os.path.join(models_root, *parts)

    dest = os.path.join(dest_dir, new_name)

    # ---- 在位守卫：目标与源完全相同 → 不动（防原地重复整理）----
    src_dir = os.path.dirname(model_path)
    if os.path.normpath(dest) == os.path.normpath(model_path):
        msgs.append("无需整理: %s" % os.path.basename(model_path))
        return model_path, msgs
    # 目标目录已是源文件所在目录且文件名不变 → 同样无需整理
    if os.path.normpath(dest_dir) == os.path.normpath(src_dir) and \
            new_name.lower() == os.path.basename(model_path).lower():
        msgs.append("已在目标目录下，无需整理: %s" % os.path.basename(model_path))
        return model_path, msgs

    if os.path.exists(dest) and os.path.normpath(dest) != os.path.normpath(model_path):
        msgs.append("目标已存在，跳过: %s" % new_name)
        return model_path, msgs

    if dry_run:
        msgs.append("将移动: %s -> %s" % (os.path.basename(model_path), os.path.relpath(dest, models_root)))
        return dest, msgs

    os.makedirs(dest_dir, exist_ok=True)
    try:
        shutil.move(model_path, dest)
        base_src, _ = os.path.splitext(model_path)
        new_base = os.path.splitext(new_name)[0]
        moved_sides = []
        for ext in _SIDE_EXTS:
            side = base_src + ext
            if os.path.exists(side):
                try:
                    shutil.move(side, os.path.join(dest_dir, new_base + ext))
                    moved_sides.append(os.path.basename(side))
                except Exception as e:
                    msgs.append("附属文件移动失败: %s (%s)" % (os.path.basename(side), e))
        # 摊平后的示例帧与权重同窝、名字是 `<主干>_image_NN.*`，`base_src + ext` 拼不出它们；
        # 不在这里一起搬，模型换了窝而示例图留在原地，序号配对与归属守卫双双失效。
        import example_media
        for fp, kind, idx in example_media.collect(model_path, include_legacy=False):
            ext = os.path.splitext(fp)[1]
            new_name_fp = (example_media.frame_name(os.path.basename(new_base), kind, idx + 1, ext)
                           if idx >= 0
                           else os.path.basename(fp).replace(os.path.basename(base_src),
                                                             os.path.basename(new_base), 1))
            try:
                shutil.move(fp, os.path.join(dest_dir, new_name_fp))
                moved_sides.append(os.path.basename(fp))
            except Exception as e:
                msgs.append("示例图移动失败: %s (%s)" % (os.path.basename(fp), e))
        # 社区 Gallery 产物（`<主干>_gallery.json` / `<主干>_gallery_NNN.*`）跟着模型走。
        import gallery_archive
        for fp, suffix in gallery_archive.collect_sidecars(model_path):
            try:
                shutil.move(fp, os.path.join(dest_dir, os.path.basename(new_base) + suffix))
                moved_sides.append(os.path.basename(fp))
            except Exception as e:
                msgs.append("Gallery 文件移动失败: %s (%s)" % (os.path.basename(fp), e))
        msgs.append("已移动: %s" % new_name)
        _log_move({"time": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
                   "src": model_path, "dest": dest, "mode": mode,
                   "sides": moved_sides})
        _remove_empty_dirs(src_dir, models_root)
    except Exception as e:
        msgs.append("移动失败: %s (%s)" % (new_name, e))
        return model_path, msgs
    return dest, msgs


def _remove_empty_dirs(start, stop_root):
    start = os.path.normpath(start)
    stop_root = os.path.normpath(stop_root)
    try:
        common = os.path.commonpath([start, stop_root])
    except ValueError:
        return
    if common != stop_root:
        return  # start 不是 stop_root 的子目录，避免误删兄弟目录
    # 保护：不删除 models_root 的直接子目录（类型根目录永不删除，防止 Forge/ComfyUI 目录消失）
    if os.path.dirname(start) == stop_root:
        return
    while start != stop_root and os.path.dirname(start) != stop_root:
        try:
            os.rmdir(start)
        except OSError:
            return
        start = os.path.dirname(start)


def cleanup_model(model_path, remove_info=True, remove_cover=True, remove_html=True,
                  remove_examples=True, log_cb=None):
    """一键清理：删除 info/封面/HTML/示例图。返回删除文件数"""
    removed = 0
    base, _ = os.path.splitext(model_path)
    targets = []
    if remove_info:
        targets += [base + ".info.json", base + ".json", base + ".txt",
                    base + ".yaml", base + ".yml", base + ".md"]
    if remove_html:
        targets.append(base + ".html")
    if remove_cover:
        # <主干>.png 是现在的封面落点；.cover.* 只留作旧数据兼容。
        targets.append(base + ".png")
        targets.append(base + ".cover.jpg")
        targets.append(base + ".cover.png")
    if remove_examples:
        examples_dir = base + ".examples"
        if os.path.isdir(examples_dir):
            targets.append(examples_dir)
        for ext in IMAGE_EXTS:
            targets.append(base + ".example" + ext)
    for t in targets:
        if os.path.isdir(t):
            try:
                shutil.rmtree(t)
                removed += 1
                if log_cb:
                    log_cb("已删除目录: %s" % t)
            except Exception as e:
                if log_cb:
                    log_cb("删除失败: %s (%s)" % (t, e))
        elif os.path.exists(t):
            try:
                os.remove(t)
                removed += 1
                if log_cb:
                    log_cb("已删除: %s" % t)
            except Exception as e:
                if log_cb:
                    log_cb("删除失败: %s (%s)" % (t, e))
    return removed


def generate_html(models, out_path, progress_cb=None):
    """生成 HTML 图例页：封面 + 名称 + 类型 + 触发词 + 链接"""
    rows = []
    total = len(models)
    for i, m in enumerate(models):
        cover = m.get("cover") or ""
        if cover and not os.path.isabs(cover):
            cover = os.path.basename(cover)
        rows.append(
            '<div class="card">'
            '<div class="cover">%s</div>'
            '<div class="name">%s</div>'
            '<div class="meta">%s</div>'
            '<div class="tags">%s</div>'
            '<div class="link">%s</div>'
            "</div>"
            % (
                '<img src="%s" loading="lazy"/>' % html_mod.escape(cover) if cover else '<div class="nopic">无封面</div>',
                html_mod.escape(m.get("name") or os.path.basename(m.get("path", ""))),
                html_mod.escape("%s · %s" % (m.get("type") or "-", m.get("baseModel") or "-")),
                html_mod.escape(" ".join(m.get("trainedWords") or []) or "-"),
                '<a href="%s" target="_blank">%s</a>' % (html_mod.escape(m.get("url") or "#"),
                                                          html_mod.escape(m.get("url") or "")) if m.get("url") else "",
            )
        )
        if progress_cb:
            progress_cb(i + 1, total)
    page = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"/>
<title>模型图例</title>
<style>
body{font-family:"Microsoft YaHei",sans-serif;background:#1e1e2e;color:#cdd6f4;margin:24px}
h1{color:#89b4fa}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:16px}
.card{background:#313244;border-radius:10px;padding:10px;overflow:hidden}
.cover{height:160px;overflow:hidden;background:#45475a;border-radius:6px;margin-bottom:8px;text-align:center}
.cover img{width:100%;height:100%;object-fit:cover}
.nopic{color:#6c7086;line-height:160px;font-size:13px}
.name{font-weight:bold;font-size:14px;margin-bottom:4px;word-break:break-all}
.meta{color:#a6adc8;font-size:12px;margin-bottom:4px}
.tags{color:#f9e2af;font-size:11px;word-break:break-all;margin-bottom:4px}
.link a{color:#89b4fa;font-size:11px;word-break:break-all}
</style></head><body><h1>模型图例 (__TOTAL__)</h1><div class="grid">
__ROWS__
</div></body></html>"""
    page = page.replace("__TOTAL__", str(total)).replace("__ROWS__", "\n".join(rows))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(page)
    return out_path
