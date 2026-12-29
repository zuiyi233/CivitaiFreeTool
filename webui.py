# -*- coding: utf-8 -*-
"""CivitaiFreeTool Web 版后端：pywebview js_api bridge
前端（web/index.html）通过 window.pywebview.api 调用；耗时任务后台线程 + 前端轮询进度。
业务逻辑复用 civitai_api / downloader / model_manager / reverse_parse / translator / config。"""
import base64
import json
import copy
import job_scheduler
import job_store
import math
import os
import pathlib
import queue
import re
import shutil
import sys
import threading
import time
import urllib.parse
import uuid

import webview

APP_VERSION = "2.17.0"

# 模型扫描快照：只缓存展示行，启动先画旧快照，再由脏位后台校准。
# 它不是状态备份，删掉只会让下一次进入模型页重新全量扫描。
MODEL_SCAN_CACHE_NAME = "model_scan_cache.json"
MODEL_SCAN_CACHE_VERSION = 1
MAX_MODEL_SCAN_CACHE_BYTES = 64 * 1024 * 1024
# translate_texts 被插件 RPC 以 60 秒超时调用；桌面端总预算留出回传余量，
# 避免 plain 协议逐条串行时插件先超时、桌面线程还被占住。
TRANSLATE_TEXTS_BUDGET_SECONDS = 45.0
TRANSLATE_TEXTS_MAX_ITEMS = 20
TRANSLATE_TEXTS_MAX_CHARS = 4000
DOWNLOAD_HISTORY_MTIME_SKEW_SECONDS = 120.0
# 批量重试 429 时按两两一组错峰放行，避免上百条任务同时冲击 C 站。
DL_RETRY_STAGGER_THRESHOLD = 3
DL_RETRY_STAGGER_SECONDS = 2.0
POWER_COUNTDOWN_S = 30.0

from functools import wraps

# ===== 封面路径索引：模型路径 -> 封面路径（落盘复用，避免每次 15 次文件探测）=====
def _cover_index_path():
    return os.path.join(config.APP_DIR, "cover_index.json")

_cover_index = None
_cover_index_dirty = False


def _cover_index_load():
    global _cover_index
    if _cover_index is None:
        try:
            with open(_cover_index_path(), "r", encoding="utf-8") as fh:
                data = json.load(fh)
            _cover_index = {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
        except Exception:
            _cover_index = {}
    return _cover_index


def _cover_index_remember(model_path, cover_path):
    global _cover_index_dirty
    if not cover_path:
        return
    _cover_missing_forget(model_path)
    idx = _cover_index_load()
    key = os.path.normcase(model_path)
    if idx.get(key) != cover_path:
        idx[key] = cover_path
        _cover_index_dirty = True


def _cover_index_save():
    global _cover_index_dirty
    if not _cover_index_dirty:
        return
    idx = _cover_index_load()
    try:
        tmp = _cover_index_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(idx, fh, ensure_ascii=False)
        os.replace(tmp, _cover_index_path())
        _cover_index_dirty = False
    except Exception:
        pass

# ===== 无封面负缓存：避免 398 条无封面模型每次启动/每个入口都重新探测 =====
_COVER_MISSING_TTL = 6 * 60 * 60
_cover_missing = None
_cover_missing_dirty = False


def _cover_missing_path():
    return os.path.join(config.APP_DIR, "cover_missing.json")


def _cover_missing_load():
    global _cover_missing
    if _cover_missing is None:
        try:
            with open(_cover_missing_path(), "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            _cover_missing = {str(k): float(v) for k, v in raw.items()
                              if isinstance(v, (int, float))} if isinstance(raw, dict) else {}
        except Exception:
            _cover_missing = {}
    return _cover_missing


def _cover_missing_get(model_path):
    idx = _cover_missing_load()
    key = os.path.normcase(model_path)
    until = idx.get(key)
    if not until:
        return False
    if until > time.time():
        return True
    idx.pop(key, None)
    globals()["_cover_missing_dirty"] = True
    return False


def _cover_missing_forget(model_path):
    global _cover_missing_dirty
    idx = _cover_missing_load()
    if idx.pop(os.path.normcase(model_path), None) is not None:
        _cover_missing_dirty = True


def _cover_missing_remember(model_path):
    global _cover_missing_dirty
    idx = _cover_missing_load()
    idx[os.path.normcase(model_path)] = time.time() + _COVER_MISSING_TTL
    _cover_missing_dirty = True


def _cover_missing_clear():
    global _cover_missing_dirty
    _cover_missing_load().clear()
    _cover_missing_dirty = True


def _cover_missing_save():
    global _cover_missing_dirty
    if not _cover_missing_dirty:
        return
    idx = _cover_missing_load()
    try:
        tmp = _cover_missing_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(idx, fh, ensure_ascii=False)
        os.replace(tmp, _cover_missing_path())
        _cover_missing_dirty = False
    except Exception:
        pass




# ===== 封面写盘：统一写 SD WebUI 认的 <模型>.<ext>，不再落 .cover.* =====
_WEBUI_PREVIEW_EXTS = ("png", "jpg", "jpeg", "webp", "gif")


def _save_cover_image(image, dest):
    low = dest.lower()
    if low.endswith((".jpg", ".jpeg")):
        image.save(dest, "JPEG", quality=95)
    elif low.endswith(".webp"):
        image.save(dest, "WEBP", quality=95)
    else:
        image.save(dest, "PNG")


def _write_cover_everywhere(model_path, image):
    """同步封面：覆盖已存在的 WebUI 预览；没有预览时新建 <模型>.png。

    SD WebUI 只认 <模型>.<ext> / <模型>.preview.<ext>，不认历史版本写的 .cover.png。
    这里不再写 .cover.png，并在写入成功后清掉遗留的 .cover.*：封面探测优先认它，
    留着就会压住新写入的图，出现「换了封面没变」。所有落点都必须留在可写、非重解析点
    的模型目录内；已有目标是符号链接/junction 时跳过，绝不跟随到目录外。
    """
    model_path = os.path.abspath(str(model_path or ""))
    base, _ = os.path.splitext(model_path)
    model_dir = os.path.dirname(base)
    if not base or not _fill_root_writable(model_dir):
        return []
    written = []
    for ext in _WEBUI_PREVIEW_EXTS:
        for cand in ("%s.%s" % (base, ext), "%s.preview.%s" % (base, ext)):
            if not os.path.isfile(cand):
                continue
            if _is_reparse_path(cand) or os.path.islink(cand):
                continue
            try:
                _save_cover_image(image, cand)
                written.append(cand)
            except Exception:
                pass
    if not written:
        for ext in ("png", "preview.png"):
            cand = "%s.%s" % (base, ext)
            if _is_reparse_path(cand) or os.path.islink(cand):
                continue
            try:
                _save_cover_image(image, cand)
                written.append(cand)
                break
            except Exception:
                pass
    if written:
        _drop_stale_covers(base)
    return written


def _drop_stale_covers(base):
    """删掉历史遗留的 <模型>.cover.*；写入失败时调用方不会走到这里，旧封面不会被提前删掉。"""
    for ext in _WEBUI_PREVIEW_EXTS:
        stale = "%s.cover.%s" % (base, ext)
        if not os.path.isfile(stale) or os.path.islink(stale) or _is_reparse_path(stale):
            continue
        try:
            os.remove(stale)
        except OSError:
            pass


def _cover_index_forget(model_path):
    """封面文件被改写后，删掉索引里的旧记录与负缓存，下一次 _cover_for 会重新探测。"""
    idx = _cover_index_load()
    if idx.pop(os.path.normcase(model_path), None) is not None:
        _cover_index_save()
    _cover_missing_forget(model_path)


def _cover_memory_forget(client, model_path):
    """丢掉该模型在内存里的封面缓存（键形如 (path, mtime, size, edge)）。"""
    try:
        with client._cover_cache_lock:
            for k in [k for k in client._cover_cache if k[0] == model_path]:
                client._cover_cache.pop(k, None)
    except Exception:
        pass


def _cover_for(model_path):
    """优先用索引里的封面路径（一次 stat），失效才退回完整探测；无封面带负缓存。"""
    if _cover_missing_get(model_path):
        return None
    idx = _cover_index_load()
    key = os.path.normcase(model_path)
    cover = idx.get(key)
    if cover and os.path.isfile(cover):
        return cover
    cover = model_manager.find_cover(model_path)
    if cover:
        _cover_index_remember(model_path, cover)
        _cover_missing_forget(model_path)
    return cover


API_KEY_REQUIRED_MSG = "请先在设置 → 目录与账号填写并保存 Civitai API Key"

def requires_civitai_key(kind="dict"):
    """Block new online work without changing local models, histories or running tasks."""
    def decorate(fn):
        @wraps(fn)
        def guarded(self, *args, **kwargs):
            if not str((getattr(self, "cfg", None) or {}).get("api_key") or "").strip():
                if kind == "bool": return False
                result = {"ok": False, "started": False, "requires_api_key": True, "msg": API_KEY_REQUIRED_MSG}
                return json.dumps(result, ensure_ascii=False) if kind == "json" else result
            return fn(self, *args, **kwargs)
        return guarded
    return decorate

import civitai_api
import asset_state
import automation_rules
import comfy_repair
import config
import cover_cache
import downloader
import example_media
import job_engine
import ext_state
import model_dispositions
import model_trials
import model_dossier
import model_index
import model_integrity
import model_consistency
import app_trash
import download_batches
import sidecar_repair
import media_library
import model_manager
import model_catalog
import related_api
import related_models
import model_toolbox
import storage_center
import workflow_trial
import path_util
import posix_compat
import tab_cleanup
import reverse_parse
import translator
import browser_bridge
from download_selection import FileChoiceBroker
import model_naming
import operation_journal
import recent_searches
import trash_restore
import saved_searches
import search_tools
import model_filters
import reference_library
import reference_import
from gui import (_download_image, _recycle_to_trash, _text_to_rules, _rules_to_text,
                 _folder_visible, _friendly_api_error)


def _json_safe(value):
    """兼容旧元数据 NaN/Infinity，但不改用户原文件，不编造数值。"""
    if isinstance(value,float) and not math.isfinite(value):return None
    if isinstance(value,dict):return {str(k):_json_safe(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [_json_safe(v) for v in value]
    return value


def _pick_cover_url(imgs):
    """选封面 URL —— 直接复用 reverse_parse.pick_cover_url（gui/webui 共用同一份判定）。

    以前这里先自行滤一遍视频，是因为 reverse_parse 那份只按 type 判、而真实库的 images[]
    里 type 字段 100% 缺失，不过滤就会把 .mp4 直链当封面下载。现在判定已收敂到
    reverse_parse.is_video_image_entry（type 或 URL 尾缀），再包一层就是两处各写一遍，
    早晚会再次分叉。只剩视频项且连 poster 也没有时返回 ''，调用方按「无封面」处理。"""
    return reverse_parse.pick_cover_url(imgs)


_VIDEO_LIMIT_FALLBACK = 0  # 读不到配置时的兜底：0=不限，与 config.video_limit_per_model 默认一致
_AUTOFILL_WAIT_MAX = 32     # 补帧闸门被占时的排队上限：批量下载要有兜底，但不许把队列长成无限清单
# 评论/评价 sidecar：桌面端下载是「模型 + 一堆同名前缀的附属文件」，所以不能像扩展那样
# 只叫 评论.txt（同目录多个模型会互相覆盖），前缀用模型文件名，内容口径与扩展一致。
_COMMENTS_SIDECAR_SUFFIX = "_评论.txt"
# 取首帧用的视频档：只为出像素，出完即删，绝不冒充模型的原片。
# 实测同一条视频 original 档 8,921,366 字节、width=460 档 2,314,133 字节（CDN 对 .mp4 也按 width 转码，
# 但返回的仍是 content-type: video/mp4——它不会给首帧 JPEG，format=/resize= 一律被忽略）。
_POSTER_VIDEO_TIER_W = 460
_POSTER_VIDEO_MAX_BYTES = 12 * 1024 * 1024   # 小档兜顶：万一某条没 params 段退回原片，也别把带宽吃掉
_POSTER_VIDEO_DEADLINE_S = 90                # 单条取帧预算：超了就跳过这一帧，不能拖住整批


def _download_video(url, dest, timeout=180, proxy=None, verify=True, max_bytes=100 * 1024 * 1024, deadline=None,
                    progress=None, cancel=None):
    """流式下载视频到本地（.tmp + 原子替换；过大/过小/失败返回 False）。与 _download_image（PIL 校验版）不同，
    视频无法用图片 magic bytes 校验，以体积下限兜底。
    max_bytes 的默认值与 config.video_max_mb 同口径（100MB）——不留一个比设置更大的暗档。
    deadline 是 time.monotonic() 的绝对截止点：socket 级 timeout 只在两次 read 之间生效，
    一条每次吐一点字节的慢流能永远不触发它，必须按墙钟斩断（补帧按帧预算传进来）。"""
    import urllib.request
    import image_gallery
    tmp = dest + ".tmp"
    created = False
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) CivitaiFreeTool/1.4",
            "Referer": "https://civitai.com/",
        })
        opener = civitai_api.build_opener(proxy, verify)
        got = 0
        # 独占创建：目录/链接形态的预置 .tmp 直接拒绝；上次中断留下的普通 .tmp 由 helper 清掉重来
        fd = image_gallery.open_exclusive_tmp(tmp)
        created = True
        with opener.open(req, timeout=timeout) as r, os.fdopen(fd, "wb") as f:
            while True:
                if deadline is not None and time.monotonic() > deadline:
                    raise TimeoutError("video download deadline exceeded")
                if cancel is not None and cancel.is_set():
                    raise InterruptedError("video download canceled")
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                got += len(chunk)
                if got > max_bytes:
                    raise ValueError("video too large")
                f.write(chunk)
                if progress is not None:
                    # 每 256KB 报一次：补帧的行不能整片下完才动一下，用户看到的"卡住"多半是没在动
                    try:
                        progress(got)
                    except Exception:
                        pass
        if got < 1024:
            os.unlink(tmp)
            return False
        os.replace(tmp, dest)
        return True
    except Exception:
        # 只清自己创建的那个 fd 对应的临时文件。无条件 `os.path.exists(tmp) and unlink` 会把
        # 独占创建刚拒绝掉的别人的文件删掉——守卫就变成了静默删除。
        if created:
            try:
                os.unlink(tmp)
            except Exception:
                pass
        return False


def _still_poster_url(img):
    """info 条目里可以当首帧静图用的 imageUrl；指向视频的一律返回 ''。

    CDN 对 .mp4 的任何档位都回吐 content-type: video/mp4（实测 width=/format=jpeg/resize= 三种写法），
    把这种串当图片交下去就是一场必败的下载，而且 poster 非空会让「没有首帧才去取帧」那条分支
    永远进不去——这一帧就此永久空白。三处读 imageUrl 的地方（补帧清单、详情、瀑布流）共用这一份判定。"""
    import image_gallery
    u = str((img or {}).get("imageUrl") or "").strip()
    return "" if not u or image_gallery.is_video_source(u) else u


def _frame_slot(fp):
    """本地文件名 → info images[] 的 0 基序号，认不出返回 -1。

    序号是「详情 / 瀑布流 / 补帧 / 抓帧回传」四条链路共用的帧身份（`<主干>_image_XX.jpg` 归第
    XX-1 帧，`<主干>_video_XX.mp4` 归同一条视频），判定必须只有一份，实现在 `example_media`。
    2.9.x 摊平之前帧叫裸名 `image_XX.jpg` 且住在 `<主干>.images/` 里，存量不搬家，
    所以这里新旧两种形状都要认：只认新形状会让老模型的详情整片空白。"""
    idx = example_media.frame_index(fp)
    return idx if idx >= 0 else example_media.legacy_frame_index(fp)


_VIDEO_FILE_EXTS = (".mp4", ".webm", ".mov", ".mkv", ".avi")

_POST_STAGES = ("metadata", "comments", "gallery", "cover", "examples", "video", "replace_old", "modelspec")
"""下载收尾可单独重跑的阶段名。与 _handle_dl_done 里的 _want(stage) 一一对应，
也是任务行 postprocess_errors[].stage 的取值域（重跑接口按它过滤/清理）。
gallery = 社区 Gallery 精选（前 N 个不同作者各取 M 条，图片+视频，NSFW 全留），落盘模型同窝。
examples = 把示例图补齐到权重同窝（`<主干>_image_NN.*`，张数按设置 max_images_per_model，0 就跳过）。
modelspec = 往 safetensors 头写 modelspec/ss_*，排在最后：它要重写整份文件，必须等落点与旧版清理
都定下来再动，而且默认关（config.modelspec_inject），因为它会让本地 SHA256 偏离 C 站那一份。"""


def _video_ext_for(url):
    """视频落盘扩展名：跟源一致。

    为什么不一律 .mp4：把 .avi 原片存成 video_XX.mp4 是在撒谎 —— 浏览器会按 mp4 解码并失败，
    而前端反查序号用的正则是 `video_(\\d+)\\.[a-z0-9]+`，认任意扩展名，所以保留真扩展名是安全的。
    """
    try:
        ext = os.path.splitext(urllib.parse.urlsplit(str(url or "")).path)[1].lower()
    except Exception:
        ext = ""
    return ext if ext in _VIDEO_FILE_EXTS else ".mp4"


def _frame_file(base, kind, idx, ext=""):
    """帧的落点：**与权重同窝**（2.9.x 起不再建 `<主干>.images/` 子目录）。

    `base` 是去了扩展名的权重路径，所以主干名就是它的 basename；命名与归属规则只在
    `example_media` 一份，别在这里再拼一次字符串。"""
    return os.path.join(os.path.dirname(os.path.abspath(base)) or ".",
                        example_media.frame_name(os.path.basename(base), kind, idx, ext))


def _local_video_file(base, idx, ext=".mp4"):
    """第 idx 个视频项的本地落盘路径（`<主干>_video_XX.<ext>`，与 `<主干>_image_XX` 首帧同索引）"""
    return _frame_file(base, example_media.VIDEO, idx, ext or ".mp4")


def _legacy_video_file(base, idx, ext=".mp4"):
    """历史形状：`<主干>.images/video_XX.<ext>`。只读，写入侧不得再产出。"""
    return os.path.join(base + example_media.LEGACY_DIR_SUFFIX, "video_%02d%s" % (idx, ext or ".mp4"))


def _video_exists(fp):
    """视频算「已落盘」的口径：>1KB。历史实现就按这条认定「已下载」，避免把截断的 mp4 当成品。"""
    try:
        return os.path.isfile(fp) and os.path.getsize(fp) > 1024
    except OSError:
        return False


def _find_local_video(base, idx):
    """已落盘的本地视频（扩展名可能不是 mp4），不存在返回 ''。新形状优先，老形状兜底。"""
    for ext in _VIDEO_FILE_EXTS:
        fp = _local_video_file(base, idx, ext)
        if _video_exists(fp):
            return fp
    for ext in _VIDEO_FILE_EXTS:
        fp = _legacy_video_file(base, idx, ext)
        if _video_exists(fp):
            return fp
    return ""


def _is_video_entry(img):
    """info.json 的 images[] 条目是否为视频：type == 'video' **或** url/imageUrl 尾缀是视频扩展名。

    实测缺陷（v2.6.28 之前只按 type 判）：真实库 479 条 images[] 里 type 字段 100% 缺失
    （条目只有 url/width/height/nsfw 四个键），于是 107 条 .mp4（占 22.3%）被当成静帧 ——
    前端 <img> 收到 content-type: video/mp4 的 1.2~2.3MB 视频字节，图片永远解码不出来，
    带宽却已经花掉；查看器再按原图档下一遍（original 档视频均值 19.4MB）。
    按尾缀兜底是安全的：.jpeg 尾缀的 60 条抽样 HEAD 全是 image/png|webp|jpeg，没有伪装成
    图片的视频。所有视频判定必须走这个入口，不要再就地写 type == 'video'。
    实现只有一份，在 reverse_parse.is_video_image_entry——gui 的封面下载链路也走它，
    两处各写一遍就会再次分叉（reverse_parse.pick_cover_url 曾因只看 type 而把 mp4 当封面）。"""
    return reverse_parse.is_video_image_entry(img)


def _video_source_url(img):
    """视频项的可播源（url 字段的 mp4 直链；缺失返回 ''）"""
    return str((img or {}).get("url") if isinstance(img, dict) else "").strip()


def _image_cap_bytes(cfg):
    """静帧单张体积上限（config.image_max_mb，默认 20MB）。
    口径唯一来源是 image_gallery.static_limit_bytes——同一配置键在两处必须算出同一个值。"""
    import image_gallery
    return image_gallery.static_limit_bytes(cfg or {})


def _video_cap_bytes(cfg):
    """视频单个体积上限（config.video_max_mb，默认 100MB；无 cfg 时也用同一默认，不留更大的暗档）"""
    import image_gallery
    return image_gallery.video_limit_bytes(cfg or {})


def _gallery_download_workers(cfg):
    """社区 Gallery 同时下载的条目数（config.gallery_download_workers，默认 24，1–64）。"""
    try:
        n = int((cfg or {}).get("gallery_download_workers", 24) or 24)
    except (TypeError, ValueError, OverflowError):
        n = 24
    return max(1, min(64, n))


def _gallery_download_connections(cfg):
    """社区 Gallery 全局连接预算（config.gallery_download_connections，默认 64，4–128）。
    单文件多 Range 连接（IDM 风格）+ 多条目并发共享这一份预算；实测 64 条约 13–18MB/s，
    128 条时代理/CDN 开始断流，默认 64。"""
    try:
        n = int((cfg or {}).get("gallery_download_connections", 64) or 64)
    except (TypeError, ValueError, OverflowError):
        n = 64
    return max(4, min(128, n))


def _gallery_meta_workers(cfg):
    """社区 Gallery 元数据（tRPC 按作者查询）并发数（config.gallery_meta_workers，默认 4，1–8）。
    每条 query 约 1–2s，串行 20 个作者要 30–60s 且几乎不占带宽；并发 4 约 2 req/s。"""
    try:
        n = int((cfg or {}).get("gallery_meta_workers", 4) or 4)
    except (TypeError, ValueError, OverflowError):
        n = 4
    return max(1, min(8, n))


def _gallery_manifest_files(root):
    """模型根下所有 `<主干>_gallery.json` 清单（去重索引补种用）。"""
    out = []
    try:
        for dirpath, _dirnames, filenames in os.walk(root):
            for name in filenames:
                if name.endswith("_gallery.json"):
                    out.append(os.path.join(dirpath, name))
    except OSError:
        return out
    return out


_THUMB_SIZE_MIN, _THUMB_SIZE_MAX = 64, 1024


def _thumb_size(size):
    """缩略图边长的唯一口径：读缓存键与写缓存键、发 CDN 的 width= 都用它，不留第二份夹取。"""
    try:
        return max(_THUMB_SIZE_MIN, min(_THUMB_SIZE_MAX, int(size)))
    except (TypeError, ValueError):
        return _THUMB_SIZE_MAX


# 缩略图响应的字节闸：与 config.image_max_mb **无关**。那个键管的是原图归档预算（可低至 1MB），
# 拿它当缩略图上限，设置一低瀑布流与详情的缩略图就会整片空白（`len(data) > cap` 直接返回 ''）。
# 请求的是 width<=1024 的转码档，正常回字节几十到几百 KB，8MB 只是「别把失控的响应读进内存」的兜顶。
_THUMB_FETCH_CAP = 8 * 1024 * 1024


def _fetch_deadline_s(cfg):
    """单帧在线读取总时限（秒，config.fetch_deadline_s，默认 120）——与 image_gallery 同一实现"""
    import image_gallery
    return int(image_gallery.fetch_deadline_seconds(cfg or {}))


def _is_reparse_path(path):
    """Windows 重解析点检测（符号链接 / junction / mount point）。

    实现收敛到 image_gallery.is_reparse_path 一份：判定理由见那里（`os.path.islink()` 对 junction
    恒为 False，而 `mklink /J` 不需要管理员权限），补帧与写封面两条链路必须同口径。"""
    import image_gallery
    return image_gallery.is_reparse_path(path)


def _max_images_per_model(cfg):
    """设置「每个模型最多保存的示例图数」→ int（0=自动路径一张都不补，上限 200 与设置面板一致）。

    这个键以前只有默认值和暴露面、没有任何实现读它——「示例图只下了一张」的账就记在这儿。
    手动「下载全部示例图」不走这里（它按用户点下的字面意思：全部）。"""
    raw = (cfg or {}).get("max_images_per_model", 5)
    if raw in (None, ""):
        raw = 5
    try:
        v = int(str(raw).strip())
    except (TypeError, ValueError):
        v = 5
    return max(0, min(v, 200))


def _video_limit_per_model(cfg):
    """设置「每个模型最多保存的视频数」→ int（0=不限）。

    以前这里写死 `_VIDEO_LIMIT_PER_MODEL = 3`：C 站一条 9/9 全是视频的示例（实测模型 1431085）
    只会落 3 条 mp4，剩下 6 条**连一句截断都不报**，用户在盘上看到的就是「示例图少了 6 条」。
    默认改成不限，闸门交给磁盘余量（`_fill_free_space_ok`）与单条体积（config.video_max_mb）——
    那两道才管得住「拉爆带宽」这个真实风险，按条数一刀切只是把缺陷藏得更深。
    要限仍然能限：设置里填几个就只落几条。"""
    raw = (cfg or {}).get("video_limit_per_model", _VIDEO_LIMIT_FALLBACK)
    if raw in (None, ""):
        raw = _VIDEO_LIMIT_FALLBACK
    try:
        v = int(str(raw).strip())
    except (TypeError, ValueError):
        v = _VIDEO_LIMIT_FALLBACK
    return max(0, min(v, 200))


def _fill_root_writable(folder):
    """摊平后帧直接落权重所在目录，守的是「这个目录本身可写、且不是重解析点」。

    历史事故：`<名>.images` 被做成指向别处的 junction，旧守卫只查「目标与模型同层」，
    realpath 的同层校验照样通过，字节就写到模型目录之外去了（image_gallery.py 的注释记着这条）。
    摊平之后没有那层子目录可以守了，等价攻击面变成**窝目录自己**被换成 junction/symlink，
    所以这里查目录本身，而不是查它与模型的关系。`os.path.islink` 对 junction 返回 False，
    必须走 `_is_reparse_path`。"""
    try:
        raw = str(folder or "").strip()
        if not raw:
            return False   # 空值不能让 abspath 兜成当前工作目录——那会把"没传路径"判成"目录可写"
        d = os.path.abspath(raw)
        if _is_reparse_path(d) or os.path.islink(d):
            return False
        return os.path.isdir(d) and os.access(d, os.W_OK)
    except (OSError, ValueError):
        return False


def _fill_dir_writable(out_dir, model_path=None):
    """补帧落盘前的目录校验：目录不能是重解析点，且必须解析到模型同层（不跟着链接写到别处）。"""
    try:
        if _is_reparse_path(out_dir) or os.path.islink(out_dir):
            return False
        real_dir = os.path.realpath(out_dir)
        if os.path.exists(out_dir) and not os.path.isdir(out_dir):
            return False
        if model_path:
            parent = os.path.realpath(os.path.dirname(os.path.abspath(model_path)))
            if os.path.dirname(real_dir) != parent:
                return False
            if real_dir != os.path.join(parent, os.path.basename(real_dir)):
                return False
        return True
    except (OSError, ValueError):
        return False


def _ensure_local_videos(base, images, proxy=None, verify=True, limit=None, max_bytes=None):
    """把 images 中的 video 项下载落盘为 `<主干>_video_XX.<ext>`，与权重同窝（跳过已存在）。

    供下载完成自动流程/下载示例图/批量下载封面共用。
    `limit`：本次最多落几条，0 或 None = 不限（调用方按 `video_limit_per_model` 传进来，别在这儿留暗档）。
    返回的是这份账 `{videos, added, skipped_cap, skipped_dir, failed}`，不是一个裸 added：
    「侧车有 9 条视频、这次落了几条、剩下的为什么没落」必须让调用方看得见。
    max_bytes 缺省取 config.video_max_mb（默认 100MB；无 cfg 时同一个默认，不留更大的暗档）。"""
    stats = {"videos": 0, "added": 0, "skipped_cap": 0, "skipped_dir": 0, "failed": 0}
    if max_bytes is None:
        max_bytes = _video_cap_bytes(None)
    if not _fill_root_writable(os.path.dirname(os.path.abspath(base))):
        stats["skipped_dir"] = 1
        return stats
    cap = None if not limit else max(0, int(limit))
    for i, im in enumerate(images or []):
        if not _is_video_entry(im):
            continue
        u = _video_source_url(im)
        if not u:
            continue
        stats["videos"] += 1
        if cap is not None and stats["added"] >= cap:
            stats["skipped_cap"] += 1
            continue
        dest = _local_video_file(base, i + 1, _video_ext_for(u))
        if _is_reparse_path(dest) or os.path.islink(dest):
            continue   # 绝不跟随符号链接/junction 往模型目录外写
        if _find_local_video(base, i + 1):
            continue
        if _download_video(u, dest, proxy=proxy, verify=verify, max_bytes=max_bytes):
            stats["added"] += 1
        else:
            stats["failed"] += 1
    return stats


def _download_image_limited(url, dest, timeout=60, proxy=None, verify=True, max_bytes=None, deadline=None,
                            meta=None, cancel=None):
    """流式下载图片到本地（.tmp + 原子替换；超限/过小/非图片格式返回 False）。

    与 gui._download_image 的唯一区别是体积上限：上限来自 config.image_max_mb，超了直接丢弃，
    绝不留下半张图（半张图会让查看器解码失败并占着缓存额度）。magic bytes 校验顺带挡住
    「.jpg 尾缀实为 mp4」这类伪装。deadline 是 time.monotonic() 的绝对截止点，
    慢流靠 socket timeout 斩不断（见 _download_video 同一说明）。
    meta 是可选出参：失败时写入 {"reason": "too_large"/"too_small"/"not_image"/"error", ...}，
    调用方据此决定「原图超限就换显示档重试」并把真实原因报到界面上，而不是只说一句网络失败。"""
    import urllib.request
    import image_gallery
    from gui import _is_image_bytes
    if max_bytes is None:
        max_bytes = _image_cap_bytes(None)

    def _note(reason, **kw):
        if meta is not None:
            meta.clear()
            meta.update({"reason": reason})
            meta.update(kw)

    tmp = dest + ".tmp"
    created = False
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) CivitaiFreeTool/1.4",
            "Referer": "https://civitai.com/",
        })
        opener = civitai_api.build_opener(proxy, verify)
        got = 0
        with opener.open(req, timeout=timeout) as r:
            try:
                length = int(r.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                length = 0
            if length > max_bytes:
                _note("too_large", size=length, limit=max_bytes)
                return False
            # 独占创建：目录/链接形态的预置 .tmp 直接拒绝；上次中断留下的普通 .tmp 由 helper 清掉重来
            fd = image_gallery.open_exclusive_tmp(tmp)
            created = True
            with os.fdopen(fd, "wb") as f:
                while True:
                    if deadline is not None and time.monotonic() > deadline:
                        raise TimeoutError("image download deadline exceeded")
                    if cancel is not None and cancel.is_set():
                        raise InterruptedError("image download canceled")
                    chunk = r.read(256 * 1024)
                    if not chunk:
                        break
                    got += len(chunk)
                    if got > max_bytes:
                        _note("too_large", size=got, limit=max_bytes)
                        raise ValueError("image too large")
                    f.write(chunk)
        if got < 100:
            os.unlink(tmp)
            _note("too_small", size=got)
            return False
        with open(tmp, "rb") as f:
            head = f.read(32)
        if not _is_image_bytes(head):
            os.unlink(tmp)
            _note("not_image")
            return False
        os.replace(tmp, dest)
        _note("")
        return True
    except Exception as e:
        if created:   # 同 _download_video：拒绝别人的 .tmp 时不能顺手把它删了
            try:
                os.unlink(tmp)
            except Exception:
                pass
        if meta is None or not meta.get("reason"):
            _note("deadline" if isinstance(e, TimeoutError) else "error", error=type(e).__name__)
        return False


def _images_fill_targets(base, images, want_videos=True, video_limit=None, want_posters=None,
                         image_limit=None, quota=None):
    """info images[] → 落窝根的帧清单 [(kind, url, dest)]，kind 为 'image' / 'video' / 'poster'。

    命名（2.9.x 摊平，契约见 docs/example-media-flatten-contract.md §1）：静帧 `<主干>_image_%02d.<ext>`、
    视频首帧 `<主干>_image_%02d.jpg`、原片 `<主干>_video_%02d.<ext>`，**全部与权重同目录**，
    不再建 `<主干>.images/` 子目录。序号语义不变：同序号的 image 与 video 就是「这条视频的首帧」，
    幂等语义也不变（已存在即跳过）。主干前缀是归属判据——一窝里可能有多个权重的帧，裸名会互抢。
    判定一律走 _is_video_entry —— 老 info 没有 type 字段，只按 type 判会把 mp4 存成静帧。
    video_limit：本次最多落几个 mp4（0/None=不限）。自动补帧必须带上限，见调用处。
    image_limit：本次最多落几张**图片**（静帧 + 视频首帧都算；None=不限）。
    自动路径按设置 max_images_per_model 限，手动「下载全部示例图」不限。
    kind='poster' 的"url"有两种：本地 mp4 路径（零网络直接取帧），或 C 站的
    `width=460` **小视频档直链**（本地还没有原片时，取一小条到临时目录出帧后即删）。
    真实库 107 个视频帧的 imageUrl 实测 100% 为空，CDN 又不肯直接给首帧 JPEG，
    首帧只能由程序从视频字节里取（video_thumb 走 Windows 外壳）——但不能为此等一整条原片。

    `quota` 是可选的出参字典（与 `_images_fill_run` 的 `state` 同一条约定）：填这一趟的账
    `{total, stills, videos, kept_stills, kept_videos, dropped_stills, dropped_videos,
      ready_stills, ready_videos}`——「侧车有多少 / 这次允许落多少 / 被哪道闸拦下几条 /
      盘上已经有几条」。静默截断是这条链路最坏的旧行为
    （9 条全是视频的示例只落 3 条，界面什么都不说），所以计数与清单必须在同一趟循环里算出来，
    **不许**在调用方再写第二份计数。
    `stills` 只数「本趟真的还要下的静帧」：`ready_*` 那几条已经问过盘上有没有、不进配额闸门，
    所以三本账相加才等于侧车里的对应总数（`total` 是所有条目，含视频条目附带的首帧）。"""
    import video_thumb
    if want_posters is None:
        want_posters = video_thumb.available()
    targets = []
    videos_left = None if not video_limit else max(0, int(video_limit))   # 0 = 不限，与 _ensure_local_videos 同口径
    images_left = None if image_limit is None else max(0, int(image_limit))
    q = {"total": 0, "stills": 0, "videos": 0,
         "kept_stills": 0, "kept_videos": 0, "dropped_stills": 0, "dropped_videos": 0,
         "ready_stills": 0, "ready_videos": 0}
    present = {}
    for fp, k, idx in example_media.collect(base):
        if idx >= 0:
            present[(k, idx)] = fp

    def slot_taken(kind, i, poster=False):
        """这个序号在盘上是否已有可用的帧（新形状或历史 `<主干>.images/` 都算）—— 有就不排队。

        摊平不搬家（2026-10-29 用户决定）意味着**旧目录那份必须继续算数**：只在窝根找文件的话，
        每次打开详情都把同一批示例图按新形状重下一份，白烧 CDN 还在窝里留下重复文件。
        "可用"的门槛与 `_fill_pending_targets` 同口径：静帧 >0B、原片 >1KB（截断的 mp4 不算成品），
        否则会连 0 字节旧文件也认成齐了，把该重下的挡掉。
        首帧再过一道纯色闸：旧的那张是黑场就放行重取，不然历史黑帧永远修不好。"""
        fp = present.get((kind, i))
        if not fp:
            return False
        try:
            size = os.path.getsize(fp)
        except OSError:
            return False
        if size <= 0 or (kind == example_media.VIDEO and size <= 1024):
            return False
        if poster:
            return not _flat_poster_needs_repair(fp)
        return True

    def take_still():
        """占一张「图片」配额；用完了这一帧就不进清单（视频原片不受此限，另按 video_limit）。"""
        nonlocal images_left
        q["stills"] += 1
        if images_left is None:
            q["kept_stills"] += 1
            return True
        if images_left <= 0:
            q["dropped_stills"] += 1
            return False
        images_left -= 1
        q["kept_stills"] += 1
        return True

    for i, im in enumerate(images or []):
        if not isinstance(im, dict):
            continue
        q["total"] += 1
        if _is_video_entry(im):
            poster = _still_poster_url(im)
            poster_dest = _frame_file(base, example_media.IMAGE, i + 1, ".jpg")
            # 先问盘上有没有，再谈配额：已在盘上的那份不该占本次预算，否则 max_images_per_model=3
            # 的库永远补不满（旧帧把额度吃光，新帧一条也进不了清单）
            if poster:
                if slot_taken(example_media.IMAGE, i):
                    q["ready_stills"] += 1
                elif take_still():
                    targets.append(("image", poster, poster_dest))
            local_video = _find_local_video(base, i + 1)   # 扩展名可能不是 mp4，取真实路径
            have_video = bool(local_video)
            mp4 = _video_source_url(im)
            if mp4 and want_videos:
                q["videos"] += 1
                if slot_taken(example_media.VIDEO, i):
                    q["ready_videos"] += 1
                elif videos_left is None or videos_left > 0:
                    vdest = _local_video_file(base, i + 1, _video_ext_for(mp4))
                    if videos_left is not None:
                        videos_left -= 1
                    q["kept_videos"] += 1
                    targets.append(("video", mp4, vdest))
                else:
                    q["dropped_videos"] += 1
            # 首帧不排队等原片。本地已有原片就零网络直接取帧；没有就**另取一条 width=460 的小视频档**
            # 到临时目录取帧后即删。实测一条视频原片 8.9~19MB、同一条的 460 档 2.3MB，而 CDN
            # 不肯直接给首帧 JPEG（width=/format=jpeg/resize= 三种写法返回的全是 content-type: video/mp4）。
            # 把 poster 排在它自己的 video 之后，纯视频模型就要先等完整片才有一张画面——
            # 真实库 108 个模型里 19 个是「示例图全是视频」，界面因此长时间停在「正在补齐示例图 0/N」。
            if want_posters and not poster:
                still_ready = slot_taken(example_media.IMAGE, i, poster=True)
                if still_ready:
                    q["ready_stills"] += 1
                elif have_video:
                    if take_still():
                        targets.append(("poster", local_video, poster_dest))
                elif mp4 and take_still():
                    targets.append(("poster", _civitai_thumb_url(mp4, _POSTER_VIDEO_TIER_W), poster_dest))
            continue
        u = str(im.get("url") or "").strip()
        if not u:
            continue
        head = u.lower().split("?")[0]
        ext = ".webp" if ".webp" in head else ".png" if ".png" in head else ".jpg"
        if slot_taken(example_media.IMAGE, i):
            q["ready_stills"] += 1
            continue
        if not take_still():
            continue
        targets.append(("image", u, _frame_file(base, example_media.IMAGE, i + 1, ext)))
    if quota is not None:
        quota.update(q)
    return targets


def _flat_poster_needs_repair(dest):
    """盘上这张 image_XX.jpg 是不是「整帧只有一个颜色」的伪首帧、需不需要重取。

    浏览器在解出画面之前 drawImage 会端出一张纯黑画布，抓帧回传把它写进了模型目录；而
    「本地已有首帧不覆盖」随后把后端外壳取帧这条真出路挡死——用户报的「首帧空白」于是换成
    「首帧一块黑」，并且再也修不好。纯色因此当成「还没落盘」，让外壳再取一次
    （写入侧 image_gallery.is_flat_image 已拦住新的黑图，这里只负责修历史留下的）。
    每个 dest 一个进程只重取一次：首帧本来就是黑场的视频（淡入开场）不然每次打开详情都要
    重下一条约 1.6MB 的参考片，把「第二次打开零 CDN」打成回归。代价是这一轮如果取帧失败
    （断网/外壳不可用），同一进程内不再重试，下次启动才会再排——纯色图本来就只是旧数据的兜底修复，
    不值得为它把参考片反复拉下来。
    repair_seen 挂在函数属性上，测试可以直接清空。"""
    seen = _flat_poster_needs_repair.repair_seen
    key = os.path.normcase(os.path.abspath(dest))
    if key in seen:
        return False
    import image_gallery
    if not image_gallery.is_flat_image_file(dest):
        return False
    if len(seen) > 4096:
        seen.clear()
    seen.add(key)
    return True


_flat_poster_needs_repair.repair_seen = set()


def _fill_pending_targets(targets):
    """过滤出真正要下的项 —— 补帧因此是幂等的。

    静帧：目标存在且有内容即算已落盘（半张图不可能出现：写盘走 .tmp + 原子替换，且有 magic bytes 校验）。
    视频：还要求 >1KB，历史实现就是按这个阈值认定「已下载」，避免把截断的 mp4 当成品。

    出来的顺序是 静帧 → 首帧 → 原片（同档内保持 info 序号顺序）：画面要先出现，整片视频最后再补。
    按 info 顺序排会让第一条 19MB 的原片挡在所有人的首帧前面，界面看起来就是卡死。"""
    pending = []
    for kind, url, dest in targets or []:
        try:
            if _is_reparse_path(dest) or os.path.islink(dest):
                continue
            if not os.path.exists(dest):
                pending.append((kind, url, dest))
                continue
            size = os.path.getsize(dest)
            if size <= 0 or (kind == "video" and size <= 1024):
                pending.append((kind, url, dest))
                continue
            if kind == "poster" and _flat_poster_needs_repair(dest):
                pending.append((kind, url, dest))
                continue
        except OSError:
            continue
    pending.sort(key=lambda t: {"image": 0, "poster": 1, "video": 2}.get(t[0], 3))
    return pending


def _fill_free_space_ok(probe_dir, cfg, kind):
    """落盘前的磁盘余量检查：余量不足返回 (False, 说明)。按当次要写的档位取上限估一遍，
    再留 32MB 安全垫；宁可跳过补帧也不把用户的模型目录写满。"""
    cap = _video_cap_bytes(cfg) if kind == "video" else _image_cap_bytes(cfg)
    reserve = min(cap, 128 * 1024 * 1024) + 32 * 1024 * 1024
    try:
        free = shutil.disk_usage(probe_dir).free
    except (OSError, ValueError):
        return False, "无法确认磁盘剩余空间，已跳过补帧"
    if free < reserve:
        return False, "磁盘剩余约 %dMB，低于本次补帧需要的 %dMB，已跳过" % (
            free // (1024 * 1024), reserve // (1024 * 1024))
    return True, ""


def _poster_probe_dir(cfg=None):
    """首帧参考片的临时目录：放在我们自己的数据目录，不放模型目录（模型目录里只该出现成品帧）。
    这是纯 scratch，不进 data_storage 的迁移白名单——换数据目录时没必要把它搬走。"""
    d = os.path.join(config.APP_DIR, "video_probe")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        return None
    return d


def _fill_progress_cb(idx, targets, state, label):
    """把"正在下什么、已经收了多少字节"写进任务状态。纯视频模型一条原片实测 8.9~19MB，
    而 done 只在整片落盘后才加一，行里长时间一动不动就等于"卡住"——那正是用户报的现象。"""
    def cb(got):
        if state is None:
            return
        try:
            state["msg"] = "正在下%s（第 %d/%d 项），已收 %.1fMB" % (
                label, idx + 1, len(targets or []), (got or 0) / 1048576.0)
        except Exception:
            pass
    return cb


def _poster_probe_fetch(src, cfg, proxy, verify, left, started, deadline_s, idx, targets, state):
    """取一小条视频档当首帧的参考片，成功返回临时路径，失败返回 None（调用方据此跳过这一帧）。

    字节与时间都单独封顶：`_POSTER_VIDEO_MAX_BYTES` 防它退回原片，
    `_POSTER_VIDEO_DEADLINE_S` 防一条慢流拖住整批（否则"补齐示例图"又要挂几分钟）。"""
    d = _poster_probe_dir(cfg)
    if not d:
        return None
    import uuid
    probe = os.path.join(d, "%s.mp4" % uuid.uuid4().hex)
    until = min(started + (deadline_s or _POSTER_VIDEO_DEADLINE_S),
                time.monotonic() + min(_POSTER_VIDEO_DEADLINE_S, max(1, int(left))))
    ok = _download_video(src, probe, timeout=min(60, max(5, int(left))), proxy=proxy, verify=verify,
                         max_bytes=_POSTER_VIDEO_MAX_BYTES, deadline=until,
                         progress=_fill_progress_cb(idx, targets, state, "首帧参考片"))
    if not ok:
        try:
            os.unlink(probe)
        except OSError:
            pass
        return None
    return probe


def _poster_probe_sweep(cfg):
    """清掉上次进程被杀时留下的参考片（正常路径每条取完即删，这里只兜崩溃残留）。"""
    d = _poster_probe_dir(cfg)
    if not d:
        return
    try:
        cutoff = time.time() - 3600
        for fn in os.listdir(d):
            if not fn.lower().endswith(".mp4") and not fn.lower().endswith(".mp4.tmp"):
                continue
            fp = os.path.join(d, fn)
            try:
                if os.path.getmtime(fp) < cutoff:
                    os.unlink(fp)
            except OSError:
                pass
    except OSError:
        pass


def _image_display_fallback(url, cfg):
    """原图超过体积上限时的显示档直链（只改官方 CDN 的可改写链接，其它返回 ''）。"""
    try:
        import image_gallery
        width, quality = _gallery_display_tier(cfg)
        return image_gallery.display_url(url, width, quality, None) or ""
    except Exception:
        return ""


def _image_download_note(meta, cfg, deadline_note="超出单帧时限，下次打开继续"):
    """把 _download_image_limited 的失败原因翻成界面能读懂的一句话。

    deadline 文案按调用方区分（契约 v1.1 第 4 条）：补帧有断点续扫兜底，说「下次打开继续」；
    参考图保存没有续扫，调用方传 deadline_note="保存超时，请重试"。
    """
    reason = (meta or {}).get("reason")
    if reason == "too_large":
        try:
            limit = int((meta or {}).get("limit") or _image_cap_bytes(cfg))
        except (TypeError, ValueError):
            limit = _image_cap_bytes(cfg)
        return "原图超过单张上限 %dMB" % max(1, limit // (1024 * 1024))
    if reason == "deadline":
        return deadline_note
    if reason == "not_image":
        return "返回内容不是图片"
    if reason == "too_small":
        return "返回内容过小，未落盘"
    return "网络或读取失败"


# 同 imageId 并发 save 竞态闸（契约 v1.1 第 6 条）：整段 save 流程（查重→下载→sidecar→登记）
# 按 imageId 进程内串行，消除双下载与孤儿文件；不同 imageId 互不阻塞。
# 键量级=已存图数，Lock 开销可忽略，不回收；跨进程的兜底仍是 register 里的 already 判定。
_REFERENCE_SAVE_LOCKS = {}
_REFERENCE_SAVE_LOCKS_GUARD = threading.Lock()


def _reference_save_guard(image_id):
    with _REFERENCE_SAVE_LOCKS_GUARD:
        return _REFERENCE_SAVE_LOCKS.setdefault(image_id, threading.Lock())


def _images_fill_run(path, targets, cfg, state=None, cancel=None, deadline_s=None):
    """串行执行补帧清单（同时只 1 张在写），进度写进 state，任何失败只记账不抛异常。

    调用方负责并发闸门（_start_images_autofill 保证全局只 1 个任务）。返回统计 dict。"""
    proxy = (cfg or {}).get("proxy_address") if (cfg or {}).get("proxy_enabled") else None
    verify = (cfg or {}).get("ssl_verify", True)
    started = time.monotonic()
    if deadline_s is None:
        deadline_s = _fetch_deadline_s(cfg)
    stats = {"total": len(targets or []), "downloaded": 0, "failed": 0, "skipped": 0,
             "downscaled": 0, "msg": ""}
    # 开工先扫一次上一轮被杀/超时留下的参考片：sweep 原本只挂在「取帧成功」之后，进程一被终止
    # 就再也没机会跑（video_probe 里的残留因此能堆到 12MB × 崩溃次数）。
    _poster_probe_sweep(cfg)
    note = ""   # 最后一项的跳过/失败原因；空清单时也要有值可报
    fail_note = ""   # 第一批失败的真实原因（原图超限/网络/解码），失败计数之外必须让用户看见
    # 磁盘余量按模型所在盘探测：帧与权重同窝，窝目录一定在，探它不会再抛错把整批误判成「空间不足」
    probe_dir = os.path.dirname(os.path.abspath(path)) if path else None
    out_dir = None

    for idx, (kind, url, dest) in enumerate(targets or []):
        if cancel is not None and cancel.is_set():
            stats["msg"] = "已取消，剩余帧未下载"
            break
        left = deadline_s - (time.monotonic() - started)
        if left <= 1:
            stats["msg"] = "超出总时限 %ds，剩余帧未下载" % int(deadline_s)
            break
        ok = False
        dep_skip = False
        note = ""
        try:
            target_dir = os.path.dirname(dest)
            if out_dir is None:
                out_dir = target_dir
                # 摊平后帧与权重同窝：守的是「窝目录本身可写且不是重解析点」，
                # 旧的「目标目录必须与模型同层」判据在这里恒假（那个目录就是模型目录自己）。
                if not _fill_root_writable(target_dir):
                    stats["skipped"] += len(targets)
                    stats["msg"] = "模型目录不可写，或是指向别处的链接，已跳过"
                    return stats
            if _is_reparse_path(dest) or os.path.islink(dest):
                # 符号链接/junction 指向别处，绝不跟随。跳过就是跳过：以前这里 skipped+1 之后
                # 又落到循环尾的 failed+1，一项算成两个坏消息，"跳过几条"和"失败几条"一起失真。
                dep_skip, note = True, "落点是指向别处的链接，未跟随"
            else:
                enough, note = _fill_free_space_ok(probe_dir or target_dir, cfg, kind)
                if not enough:
                    dep_skip = True
                elif kind == "video":
                    ok = _download_video(url, dest, timeout=min(180, max(5, int(left))), proxy=proxy,
                                         verify=verify, max_bytes=_video_cap_bytes(cfg),
                                         deadline=started + deadline_s,
                                         progress=_fill_progress_cb(idx, targets, state, "视频原片"))
                    if not ok:
                        note = "视频原片下载失败"
                elif kind == "poster":
                    # url 有两种：本地 mp4 路径（零网络取帧），或 C 站 width=460 的小视频档直链。
                    import video_thumb
                    src = str(url or "")
                    probe = None
                    if state is not None:
                        state["msg"] = "正在取视频首帧（第 %d/%d 项）" % (idx + 1, len(targets or []))
                    if src.lower().startswith(("http://", "https://")):
                        # 本地还没有原片：只为出这一帧取一小条视频档，落在我们自己的数据目录、取完即删。
                        # 模型目录里因此只会出现 image_XX.jpg，不会落下半个视频或临时文件。
                        probe = _poster_probe_fetch(src, cfg, proxy, verify, left, started, deadline_s,
                                                    idx, targets, state)
                        if probe is None:
                            note = "首帧参考片没取到，这一帧留到下次"
                            dep_skip = True
                    elif not os.path.isfile(src):
                        # 首帧依赖原片。原片没落成（_download_video 走原子替换，失败即不留文件）算跳过，
                        # 不再记一次"失败"——一次下载故障被计成两个坏消息，还会把根因说成取不到首帧。
                        note = "视频原片没落成，首帧跳过"
                        dep_skip = True
                    if not dep_skip:
                        # 盘上已有的是纯色伪首帧就覆盖重取（见 _flat_poster_needs_repair）；
                        # 已经有画面才守住「不覆盖」——排队和执行之间前端可能刚抓回一张好图。
                        import image_gallery
                        flat = (image_gallery.is_flat_image_file(dest)
                                if os.path.isfile(dest) else False)
                        if os.path.isfile(dest) and not flat:
                            ok, dep_skip, note = False, True, "首帧已有画面，未覆盖"
                        else:
                            ok = video_thumb.first_frame(probe or src, dest, max_size=640, overwrite=flat)
                            if not ok:
                                note = "本机取不到视频首帧：%s" % (video_thumb.last_error() or "未知原因")
                    if probe:
                        try:
                            os.unlink(probe)
                        except OSError:
                            pass
                        _poster_probe_sweep(cfg)
                else:
                    meta = {}
                    ok = _download_image_limited(url, dest, timeout=min(60, max(5, int(left))), proxy=proxy,
                                                 verify=verify, max_bytes=_image_cap_bytes(cfg),
                                                 deadline=started + deadline_s, meta=meta)
                    if not ok and meta.get("reason") == "too_large":
                        # 原图是 PNG 大图（实测 22MB）时会被 image_max_mb 拦下，而同一张的显示档
                        # 只有几百 KB。不降档就等于「明明看得见示例图，补帧却永远失败」。
                        tier_url = _image_display_fallback(url, cfg)
                        if tier_url and tier_url != url:
                            meta2 = {}
                            ok = _download_image_limited(
                                tier_url, dest, timeout=min(60, max(5, int(left))), proxy=proxy,
                                verify=verify, max_bytes=_image_cap_bytes(cfg),
                                deadline=started + deadline_s, meta=meta2)
                            if ok:
                                stats["downscaled"] += 1
                                note = "原图超过体积上限，已存显示档"
                            else:
                                note = "原图超过体积上限，显示档也没取到"
                        else:
                            note = "原图超过体积上限，且无法改用显示档"
                    elif not ok:
                        note = _image_download_note(meta, cfg)
        except Exception:
            ok = False
        if ok:
            stats["downloaded"] += 1
        elif dep_skip:
            stats["skipped"] += 1
        else:
            stats["failed"] += 1
            if note and not fail_note:
                fail_note = note
        if state is not None:
            state["done"] = state.get("done", 0) + 1
            state["downloaded"] = stats["downloaded"]
            state["failed"] = stats["failed"]
            state["skipped"] = stats["skipped"]
            state["downscaled"] = stats["downscaled"]
    if not stats["msg"]:
        # 失败原因也要能冒出来：全批一张没成时，界面不能只说"无需补帧"
        reason = note if (stats["skipped"] or (note and not stats["downloaded"])) \
            else ("补帧完成" if stats["downloaded"]
                  else ("补帧失败 %d 帧" % stats["failed"] if stats["failed"] else "无需补帧"))
        if stats["failed"] and not stats["downloaded"] and "失败" not in reason:
            reason = "补帧失败 %d 帧：%s" % (stats["failed"], reason or fail_note or "原因未知")
        if stats["failed"] and stats["downloaded"] and "失败" not in reason:
            reason += "（另有 %d 帧失败%s）" % (stats["failed"], ("：" + fail_note) if fail_note else "")
        if stats["downscaled"]:
            if reason == "补帧完成":
                reason = "%d 帧存为显示档（原图超过单张上限）" % stats["downscaled"]
            else:
                reason += "，%d 帧存为显示档（原图超过单张上限）" % stats["downscaled"]
        stats["msg"] = reason
    return stats


# 旧版把本地原图按 4096/q94 存过预览，单张能到几 MB（实测缓存里最大 4.5MB）。
# 这类无档位旧缓存超过 1MB 时按显示档重编码一次，之后命中 ':w1440q80' 的轻量缓存；
# 小于 1MB 的旧预览继续原样服务，不为统一格式让每次打开都重解码。
_DISPLAY_CACHE_MIGRATE_BYTES = 1024 * 1024


def _gallery_display_tier(cfg):
    """显示档参数（config.gallery_display_width / gallery_display_quality）。
    返回 (max_width, quality)，脏值/缺键退回安全默认（老用户配置里没有这两个键）。"""
    try:
        width = int((cfg or {}).get("gallery_display_width", 1440))
    except (TypeError, ValueError, OverflowError):
        width = 1440
    try:
        quality = int((cfg or {}).get("gallery_display_quality", 80))
    except (TypeError, ValueError, OverflowError):
        quality = 80
    return max(256, min(4096, width)), max(40, min(100, quality))


def _gallery_preview(item, cfg, **extra):
    """查看器显示档预览：把 gallery_display_width / gallery_display_quality 交给 image_gallery.preview。

    只有「显示」走这一档 —— save_gallery_image / copy_gallery_image / get_gallery_cached 继续按原图档读，
    不受这里影响。参数按 image_gallery.preview 的实际签名过滤：上游还没接档位时退回它自己的默认档，
    绝不因为签名对不上就丢帧或改数据来源。体积/时限上限（image_max_mb / video_max_mb / fetch_deadline_s）
    由 cfg 一起传下去，image_gallery 侧自取；本文件内的落盘下载则显式带上上限。"""
    import inspect
    import image_gallery
    width, quality = _gallery_display_tier(cfg)
    wanted = {"max_width": width, "quality": quality}
    try:
        params = inspect.signature(image_gallery.preview).parameters
    except (TypeError, ValueError):
        params = {}
    accepts_any = any(p.kind is p.VAR_KEYWORD for p in params.values())
    kwargs = {k: v for k, v in {**wanted, **extra}.items() if accepts_any or k in params}
    return image_gallery.preview(item, cfg, **kwargs)


def _file_uri(fp):
    """绝对路径 → file:/// URI（空路径或异常返回 ''）。

    窗口模式（pywebview 的 file:// 页面）下同源可播；浏览器兜底模式（http origin）里 Chromium
    拒载 file:/// 子资源，由前端换成同源 /api/media?p=<绝对路径>（docs/media-gallery-contract.md
    §本地落盘视频分流）。本地视频条目同时带 local_path，就是为了让改写有原始路径可用。"""
    if not fp:
        return ""
    try:
        import pathlib
        return pathlib.Path(fp).as_uri()
    except Exception:
        return ""


def _civitai_thumb_url(u, width=460):
    """C 站图片 URL 改写为缩略图版本；非 image.civitai.com 原样返回。

    真实 URL 为四段式 https://image.civitai.com/{auth}/{contentHash}/{params}/{file}，
    params 段常见 original=true（原图，几 MB）。缩略 = 把 params 段里的 original=true
    替换为 width=N（C 站官方转码用法）。**禁止**盲插新段——会产出无效 URL（404 空帧）。"""
    try:
        from urllib.parse import urlsplit, urlunsplit
        s = urlsplit(u or "")
        if s.scheme != "https" or s.hostname != "image.civitai.com":
            return u
        parts = [seg for seg in s.path.split("/") if seg]
        for i, seg in enumerate(parts):
            if "=" in seg:
                kv = dict(item.split("=", 1) for item in seg.split(",") if "=" in item)
                if "original" in kv:
                    kv["original"] = None  # 原图标记与缩略互斥，去掉
                kv["width"] = str(int(width))
                parts[i] = ",".join(f"{k}={v}" for k, v in kv.items() if v is not None)
                return urlunsplit((s.scheme, s.netloc, "/" + "/".join(parts), "", ""))
        # 无 params 段（罕见）：原样返回，宁可不缩略也不产出无效 URL
    except Exception:
        pass
    return u


# 瀑布流帧的缩略档宽度：_civitai_thumb_url 的默认档、磁盘缓存键与后台入盘必须同一个值，
# 否则「浏览器拿的那一档」和「我们存进盘的那一档」会错开，第二次照样不命中。
_WATERFALL_THUMB_W = 460
# 详情缩略条的档位：与 get_cover_b64 的默认 size、详情本地帧的 thumbnail((512,512)) 同数。
# 后端出帧与前端补图分属两个数时，同一帧会被取两次、落盘两份，第二次打开详情还要再跑一趟网络。
_DETAIL_THUMB_W = 512


def _todo_label(url):
    """从模型链接里取个可读名字（没存 label 的老条目用）：优先 slug，退化为「模型 ID」"""
    m = re.search(r"/models/(\d+)(?:/([^/?#]+))?", url or "")
    if not m:
        return (url or "")[:60]
    slug = (m.group(2) or "").strip()
    if slug:
        return slug.replace("-", " ").replace("_", " ").strip()
    return "模型 %s" % m.group(1)


def _vkey(name):
    """语义化版本排序键：v1 < v1.1 < v1.2 < v1.10 < v2（数字段按数值比，字母段按字典序）

    用于「同底模可用版本」下拉的排序 —— 绝不能用字符串排序（v1.10 会排到 v1.2 前面）。
    """
    parts = re.findall(r"\d+|[A-Za-z]+", str(name or ""))
    out = []
    for p in parts[:10]:
        out.append((0, int(p), "") if p.isdigit() else (1, 0, p.lower()))
    return out


class Api(related_api.RelatedApiMixin):
    def __init__(self):
        self._file_choices = FileChoiceBroker()
        self.cfg = config.load()
        try:
            config.migrate_secrets()
        except Exception:
            pass
        from system_proxy import enable_detected_proxy
        if enable_detected_proxy(self.cfg):config.save(self.cfg)
        self.api = self._new_api()
        try:
            self.job_engine = job_engine.JobEngine(
                os.path.join(config.APP_DIR, "job_engine.sqlite3"))
        except Exception as exc:
            self.job_engine = None
            self.job_engine_error = str(exc)[:300]
        self.dl = downloader.Downloader(self.cfg, on_update=self._on_dl_update,
                                        job_engine=self.job_engine)
        # 批量入队与下载线程解耦：桥/扩展一次提交几百条 URL 时，不能每条起一个线程。
        self._enqueue_queue = queue.Queue(maxsize=2000)
        self._enqueue_workers = []
        self._enqueue_lock = threading.Lock()
        # 浏览器桥：Chrome 扩展一键下载当前页面（127.0.0.1 本地 HTTP，静默失败）
        # from_bridge 版要多收一个 caps（能力协商：对面能不能吃 bundle 令牌决定要不要分流）
        browser_bridge.set_download_handler(self.dl_submit_url_from_bridge)
        _set_direct = getattr(browser_bridge, "set_direct_download_handler", None)
        if callable(_set_direct):
            _set_direct(self.dl_submit_direct_from_bridge)
        browser_bridge.set_api(self)     # 浏览器模式：/api/rpc 的方法调用目标
        _set_cover = getattr(browser_bridge, "set_cover_handler", None)
        if callable(_set_cover):
            _set_cover(self.cover_http)
        browser_bridge.set_archive_handlers(config_fn=self.archive_config,
                                            write_fn=self.archive_write,
                                            done_fn=self.archive_done,
                                            check_fn=self.library_check)
        # 状态接口是后来加的：旧桥/测试替身没有这个 setter 时只关闭该端点，不影响构造
        _set_model_status = getattr(browser_bridge, "set_model_status_handler", None)
        if callable(_set_model_status):
            _set_model_status(self.model_status)
        _set_model_trial = getattr(browser_bridge, "set_model_trial_handler", None)
        if callable(_set_model_trial):
            _set_model_trial(self.set_model_trial_mark)
        # 扩展状态上收（docs/ext-state-contract.md）：旧桥没有这个 setter 时同样只关端点
        _set_ext_state = getattr(browser_bridge, "set_ext_state_handlers", None)
        if callable(_set_ext_state):
            _set_ext_state(config_get_fn=self.ext_config_get,
                           config_patch_fn=self.ext_config_patch,
                           history_append_fn=self.ext_history_append,
                           history_get_fn=self.ext_history_get)
        _set_reveal = getattr(browser_bridge, "set_reveal_handler", None)
        if callable(_set_reveal):
            _set_reveal(self.reveal_registered_path)
        self._dl_asked_move = set()   # 本次会话已询问过移动的任务 id
        self._paid_skipped = []       # 付费/未解锁被入队闸拦下的记录（不进任务表）
        self.lock = threading.Lock()
        # 模型管理
        self.model_rows = []
        # 模型列表脏位：下载收尾/移动完成后置位，进入模型页自动扫描一次；扫描成功即清零
        self._mm_dirty = False
        self._model_index_cache = None
        self._model_index_key = None
        self._model_index_rows = None
        self._comfy_status_cache = None
        self._workflow_usage_cache = None
        self._analyzed_workflows = None
        self._pending_dep_request = None
        self._dep_req_rev = 0
        self._dep_req_at = 0.0
        self._model_inventory = None
        self._model_scan_cache = {}
        self._storage_report_cache = {}
        # 封面缩略图缓存：{(path, source, mtime_ns, size, edge[, seq]): JPEG bytes}
        # 内存只放原始字节；返回旧 RPC 契约时再按调用方需要编码，避免每次命中都重新 base64。
        self._cover_cache = {}
        self._cover_cache_lock = threading.RLock()
        self._cover_stats = {"memory_hits": 0, "disk_hits": 0, "misses": 0,
                             "corrupt": 0, "served": 0, "bytes": 0, "ms": 0.0,
                             "last_ms": 0.0, "requests": 0}
        self._cover_tokens = None
        self._cover_tokens_lock = threading.RLock()
        self._cover_disk_stats_cache = None
        self._cover_disk_stats_at = 0.0
        self.mm_checked_paths = []
        self.mm_progress = {"running": False, "total": 0, "done": 0, "msg": "", "result": None}
        # 状态 schema：旧版本先备份再迁移；失败只记录，不阻止应用启动。
        self.state_schema_result = {}
        try:
            import state_schema
            self.state_schema_result = state_schema.ensure(config.APP_DIR)
        except Exception as exc:
            self.state_schema_result = {"ok": False, "msg": str(exc)[:180]}
        # 统一作业中心：持久化最近 200 条；上次运行中的任务在启动时标为 interrupted。
        self.job_store = job_store.JobStore(os.path.join(config.APP_DIR, "jobs.json"))
        self.job_scheduler = job_scheduler.TaskScheduler(self.job_store)
        self.operation_journal_path = os.path.join(config.APP_DIR, "operation_journal.json")
        self.saved_search_path = os.path.join(config.APP_DIR, "saved_searches.json")
        self.recent_search_path = os.path.join(config.APP_DIR, "recent_searches.json")
        try:
            self.job_store.mark_interrupted()
        except OSError:
            pass
        self._job_cancel_events = {}
        self._mm_cancel = False          # 长任务的中断标志（检查更新/查重/扫描共用）
        # 更新检测状态 + 缓存（model_updates.json：{path: {...}}）
        self._mm_upd_state = {"running": False, "total": 0, "done": 0, "newer": 0, "other_base": 0,
                              "msg": "", "checked_at": 0, "items": {}}
        self._updates = self._load_updates()
        # 模型更新订阅：只缓存通知，不自动下载；已有订阅时启动后台到期检查。
        self._model_watch_path = os.path.join(config.APP_DIR, "model_watch.json")
        self._watch_state = {"running": False, "checked_at": 0, "msg": "",
                             "new": 0, "errors": []}
        self._watch_stop = threading.Event()
        try:
            import model_watch
            if (self.cfg.get("model_watch_enabled") is True
                    and model_watch.summary(self._model_watch_path).get("total")):
                self._watch_thread_started = True
                threading.Thread(target=self._watch_loop, daemon=True).start()
        except Exception:
            pass
        # 扩展「模型下载状态」：历史 ID 回填缓存 + 自动扫描节流（见 model_status）
        self._status_hist_meta = {}
        self._status_scan_started_at = 0.0
        self.mm_scan_state = {"running": False, "rows": [], "msg": ""}
        try:
            self._load_model_scan_snapshot()
        except Exception:
            pass
        self.rp_rows = []
        self._rp_launch_lock = threading.RLock()
        self._rp_state = {"running": False, "paused": False, "done": 0, "total": 0}
        self._rp_pause_ev = threading.Event()
        self._rp_stop_ev = threading.Event()
        # ===== 资源库 =====（契约 §5.4 追加字段；状态字典名加下划线前缀——
        # 同名的实例属性会遮蔽 §5.2 的 RPC 方法 lib_scan_state()，桥侧 getattr 取到的就是 dict 而不是方法）
        self.media_lib = None            # 懒建（见 _media_lib()）
        self._lib_scan_st = {"running": False, "phase": "", "done": 0, "total": 0,
                             "msg": "", "roots": [], "errors": []}
        self._lib_cancel = threading.Event()
        self._lib_thumb_sem = threading.Lock()
        self._lib_scan_lock = threading.Lock()  # 只在「查 running + 置 running」那一小段持有：与缩略图锁职责不同
        self._lib_last_scan_at = 0.0     # 会话内上次扫描完成时刻（rescan_if_stale 的 60s 阈值参照）
        # set_media_roots 由 A6 并发落地：属性不存在时跳过，保证本文件在旧桥上仍可导入/构造
        _set_media_roots = getattr(browser_bridge, "set_media_roots", None)
        if callable(_set_media_roots):
            _set_media_roots(self._media_roots_for_bridge)
        # 桥在所有端点要读的状态之后才启动：model_status 直接用 self.mm_scan_state / self._updates，
        # 早一步开监听就会在启动瞬间给扩展回 500（而不是"还没就绪"的明确状态）。
        browser_bridge.start(version=APP_VERSION)
        # 封面缓存 GC 与 token 清单不阻塞启动：只清派生缩略图，不碰模型/用户封面。
        try:
            threading.Thread(target=self._cover_cache_startup, daemon=True).start()
        except Exception:
            pass
        # 所有回调依赖都初始化后再恢复。重启只恢复记录，不擅自开始网络下载。
        self.dl.load_tasks(resume=False)
        # MCP HTTP 侧车：冻结版随桌面端常驻；失败静默，不阻塞 UI/下载（源码运行不启动）。
        try:
            import mcp_autostart
            mcp_autostart.maybe_start(config.INSTALL_DIR, self.cfg)
        except Exception:
            pass
        # 恢复点定时：默认关；到间隔才在后台创建一次，绝不阻塞启动
        if self.cfg.get("recovery_enabled") is True:
            threading.Thread(target=self._recovery_startup_check, daemon=True).start()

    def _new_api(self):
        return civitai_api.CivitaiAPI(
            self.cfg.get("api_key", ""), 20,
            self.cfg.get("proxy_address") if self.cfg.get("proxy_enabled") else None,
            self.cfg.get("ssl_verify", True),
            site_base=self.cfg.get("site_domain", ""))

    # ---------------- 下载完成回调 ----------------
    def _on_dl_update(self, task):
        """Downloader 状态回调：任务完成时后台生成 metadata + 下载封面"""
        if task.status in (downloader.ST_DONE, downloader.ST_ERROR, downloader.ST_CANCELED):
            try:
                self._catalog_reconcile_task(task)
            except Exception:
                pass
        if task.status in (downloader.ST_ERROR, downloader.ST_CANCELED):
            if task.status == downloader.ST_ERROR and not getattr(task, "_automation_failed_fired", False):
                task._automation_failed_fired = True
                try:
                    self._automation_fire("download.failed", self._automation_row_for_task(task))
                except Exception:
                    pass
            if getattr(task, "_history_status_cached", None) != task.status:
                task._history_status_cached = task.status
                self._journal_update_status(
                    task, "failed",
                    str(getattr(task, "error", "") or ("已取消" if task.status == downloader.ST_CANCELED else "下载失败")))
                threading.Thread(target=self._cache_history_task, args=(task,), daemon=True).start()
            return
        if task.status != downloader.ST_DONE or getattr(task, "_metadata_started", False):
            return
        task._metadata_started = True
        threading.Thread(target=self._handle_dl_done, args=(task,), daemon=True).start()

    def _note_postprocess_error(self, task, stage, err):
        """下载已完成、但收尾（元数据/封面/视频/旧版清理）失败时留痕。

        为什么不再静默：这些收尾原先一律 `except: pass`，用户只看到队列「已完成」，模型在库里
        却没有名字/类型/海报 —— 「下载成功但库是坏的」是最难排查的状态之一。失败要写进 error.log，
        并挂到任务行上（get_tasks 暴露 postprocess_errors），列表与自动化接口都看得见。
        """
        try:
            self.log_error("dl_done", "%s 失败 [%s] %s" % (
                stage, (task.info or {}).get("filename") or getattr(task, "filename", ""),
                str(err)[:600]))
        except Exception:
            pass
        try:
            info = task.info if isinstance(task.info, dict) else {}
            errs = info.get("postprocess_errors")
            if not isinstance(errs, list):
                errs = []
                info["postprocess_errors"] = errs
            if len(errs) < 20:
                errs.append({"stage": stage, "error": str(err)[:300]})
            task.info = info
        except Exception:
            pass

    def _note_media_stats(self, task, stage, stats):
        """把「侧车有多少媒体 / 这次落了几条 / 剩下的为什么没落」挂到任务行的 postprocess.media。

        截断必须可见：9/9 全是视频的示例以前只落 3 条 mp4，任务行和界面上都看不出少了 6 条，
        用户只能靠翻目录发现。配额拦下的、磁盘余量拒掉的、单条体积超限的都算「没落」，
        但原因分开记，别混成一句「失败」。"""
        try:
            if not isinstance(stats, dict) or not stats:
                return
            info = task.info if isinstance(task.info, dict) else {}
            pp = info.get("postprocess")
            if not isinstance(pp, dict):
                pp = {}
                info["postprocess"] = pp
            media = pp.get("media")
            if not isinstance(media, dict):
                media = {}
                pp["media"] = media
            media[stage] = dict(stats)
            task.info = info
        except Exception:
            pass

    def _annotate_modelspec(self, task, dest):
        """按设置往 safetensors 头写 modelspec/ss_*，并把双哈希登记进侧车与任务行。

        为什么必须登记：改头 = 改字节。下载时的校验发生在改写**之前**（所以那一关是干净的），
        但之后的重算哈希、扩展端按 SHA256 去重、更新影响分析与回滚都拿 `actual_sha256` 当身份。
        不记 `original_sha256` 就等于让下游把「我们自己的改写」判成文件损坏。"""
        import modelspec_meta
        info = {}
        try:
            source = model_manager.find_info_file(dest)
            if source:
                with open(source, encoding="utf-8") as f:
                    info = json.load(f) or {}
        except Exception:
            info = {}
        if not isinstance(info, dict):
            info = {}
        spec = modelspec_meta.build_spec(
            info, base_model=(task.info or {}).get("baseModel") or info.get("baseModel"),
            model_name=info.get("name") or (task.info or {}).get("modelName"),
            author=((info.get("creator") or {}).get("username")
                    if isinstance(info.get("creator"), dict) else info.get("creator")))
        res = modelspec_meta.annotate(dest, spec)
        self._note_media_stats(task, "modelspec", res)
        if not res.get("ok") or not res.get("changed"):
            return res
        # 侧车登记：`.civitai.info` 是 C 站原文的镜像，往里加自己的键会污染它，
        # 所以只登记进我们生成的 `.json`（读侧认的就是它）。
        try:
            side = os.path.splitext(dest)[0] + ".json"
            if os.path.isfile(side):
                with open(side, encoding="utf-8") as f:
                    doc = json.load(f) or {}
                if isinstance(doc, dict):
                    doc["modelspec_annotated"] = True
                    doc["original_sha256"] = res.get("original_sha256") or ""
                    doc["local_sha256"] = res.get("local_sha256") or ""
                    with config._json_write_lock:
                        config._save_json_atomic(side, doc)
        except Exception as e:
            self._note_postprocess_error(task, "modelspec", "侧车登记双哈希失败：%s" % str(e)[:120])
        return res

    def _handle_dl_done(self, task, stages=None, repair=False):
        """下载完成后收尾。stages 限定跑哪几段（None=全部）；repair=True 时同步拉视频，
        并在 task.info['postprocess_repair'] 上写完成标记，供 /tasks/repair 等待。"""
        want = None if stages is None else {s for s in stages if s in _POST_STAGES}
        marker = None
        # status=done 只代表「传输结束」，收尾线程此时还在写 sidecar/封面。自动化层要判断
        # 「收尾真的完了」只能看这个标记（download(wait=1,verify=1) 曾因此假失败）。
        info = task.info if isinstance(task.info, dict) else {}
        info["postprocess"] = {"stages": sorted(want) if want is not None else list(_POST_STAGES),
                               "started_at": time.time(), "done": False}
        task.info = info

        def _want(stage):
            return want is None or stage in want

        if repair:
            cleared = want if want is not None else set(_POST_STAGES)
            info["postprocess_errors"] = [
                e for e in (info.get("postprocess_errors") or [])
                if not isinstance(e, dict) or e.get("stage") not in cleared]
            marker = {"stages": sorted(cleared), "started_at": time.time(), "done": False}
            info["postprocess_repair"] = marker
            task.info = info
        try:
            dest = os.path.join(task.dest_dir, task.filename)
            if not os.path.exists(dest):
                return
            if task.verification_status == "verified" and task.actual_sha256:
                try:
                    self._hash_index_ingest(dest, task.actual_sha256)
                except Exception as e:
                    try:
                        self.log_error("hash_index",
                                       "下载完成后回填内容索引失败（已跳过）: %s" % e)
                    except Exception:
                        pass
            base = os.path.splitext(dest)[0]
            meta = (task.info or {}).get("meta") or {}
            # A later strict, verified re-download is not the formerly associated mismatched file.
            if task.verification_status == 'verified' and (task.info or {}).get('manual_binding'):
                import copy
                meta = copy.deepcopy(meta)
                m = meta.get('info') or {}
                m.pop('association', None); m.pop('localSha256', None)
                for f in m.get('files') or []:
                    if isinstance(f,dict) and 'civitaiHashes' in f:
                        f['hashes'] = f.pop('civitaiHashes')
                task.info['meta'] = meta
                task.info.pop('manual_binding', None)
            # 1) metadata 文件（按配置）
            if _want("metadata") and self.cfg.get("gen_metadata", True):
                fmt = self.cfg.get("metadata_format", "sd")
                m = meta.get("info")
                sd = meta.get("sd")
                try:
                    # ① 完整 C 站元数据（.civitai.info）：本应用的详情页/图片画廊/名字类型/底模
                    #    都依赖它，因此**始终写入**（与 metadata_format 无关）
                    if m:
                        with open(base + ".civitai.info", "w", encoding="utf-8") as f:
                            json.dump(m, f, ensure_ascii=False, indent=2)
                    # ② WebUI 可读的扁平 json（按设置：sd / civitai / both）
                    if fmt in ("sd", "both") and sd:
                        with open(base + ".json", "w", encoding="utf-8") as f:
                            json.dump(sd, f, ensure_ascii=False, indent=2)
                except Exception as e:
                    self._note_postprocess_error(task, "metadata", e)
            # 1.5) 评论/评价文本（<名>_评论.txt）：评论只有 C 站 tRPC 拿得到，公开 /api/v1 没这个能力。
            #      没 Key / Key 失效 / 限流一律跳过并写进 error.log，绝不让下载主流程失败。
            if _want("comments") and self.cfg.get("archive_comments", True):
                try:
                    self._archive_comments_sidecar(task, base)
                except Exception as e:      # 尽力而为的补充产物：出问题只留日志
                    try:
                        self.log_error("comments", "评论归档异常（已跳过，不影响下载）: %s" % e)
                    except Exception:
                        pass
            # 1.6) 社区 Gallery 精选（<名>_gallery_NNN.* + <名>_gallery.json）：tRPC image.getInfinite
            #      前 N 个不同作者各取 M 条，图片+视频，NSFW 全留，落盘模型同窝；尽力而为。
            if _want("gallery") and self.cfg.get("archive_gallery", True):
                try:
                    self._archive_gallery_sidecar(task, base, repair=repair)
                except Exception as e:
                    try:
                        self.log_error("gallery", "社区 Gallery 归档异常（已跳过，不影响下载）: %s" % e)
                    except Exception:
                        pass
            # 2) 封面：先复用队列历史/详情缓存，没有再走本地代理下载；视频 mp4 同批落盘。
            if (_want("cover") or _want("video")) and self.cfg.get("download_cover", True):
                imgs = (meta.get("info") or {}).get("images") or []
                cover_url = _pick_cover_url(imgs)
                proxy_cfg = self.cfg.get("proxy_address") if self.cfg.get("proxy_enabled") else None
                verify_cfg = self.cfg.get("ssl_verify", True)
                if cover_url and _want("cover"):
                    try:
                        saved = self._ensure_download_preview(
                            dest, meta.get("info") or {}, getattr(task, "id", ""),
                            allow_network=False)
                        if not saved:
                            target = base + ".preview.png"
                            if not _fill_root_writable(os.path.dirname(os.path.abspath(dest))):
                                raise OSError("模型目录是符号链接/junction 或不可写，已拒绝写入封面")
                            if _is_reparse_path(target) or os.path.islink(target):
                                raise OSError("封面目标是符号链接/junction，已拒绝")
                            if _download_image(cover_url, target,
                                               proxy=proxy_cfg, verify=verify_cfg, cfg=self.cfg):
                                _cover_index_forget(dest)
                                _cover_memory_forget(self, dest)
                    except Exception as e:
                        self._note_postprocess_error(task, "cover", e)
                has_video = any(_is_video_entry(im) and _video_source_url(im) for im in imgs)
                if has_video and _want("video"):
                    def _fetch_videos():
                        try:
                            stats = _ensure_local_videos(
                                base, imgs, proxy=proxy_cfg, verify=verify_cfg,
                                limit=_video_limit_per_model(self.cfg),
                                max_bytes=_video_cap_bytes(self.cfg))
                            self._note_media_stats(task, "video", stats)
                        except Exception as e:
                            self._note_postprocess_error(task, "video", e)
                    # 重跑时同步执行：否则「重跑完成」会比视频落盘早到，等待方会误判成功
                    if repair:
                        _fetch_videos()
                    else:
                        threading.Thread(target=_fetch_videos, daemon=True).start()
            # 3) 示例图补齐（落权重同窝）：扩展/桥发起的下载也走同一套补帧链路。
            if _want("examples"):
                try:
                    # mp4 归上面 video 那段管，避免同一条视频被两条链路各拉一遍。
                    videos_covered = _want("video") and bool(self.cfg.get("download_cover", True))
                    if repair:
                        fill = self._fill_examples_now(dest, want_videos=not videos_covered)
                    else:
                        fill = self._start_images_autofill(dest, "download", want_videos=not videos_covered)
                    self._note_media_stats(task, "examples", fill)
                except Exception as e:
                    self._note_postprocess_error(task, "examples", e)
            # Completed files stay where the user classified them. Global target only affects
            # future downloads; relocation is exclusively an explicit move action.
            # 4) 「更新下载」完成：按设置处理旧版本（默认保留；删除走回收站，可还原）
            try:
                old = str((task.info or {}).get("replace_old") or "")
                keep = str(self.cfg.get("update_keep_old", "keep") or "keep").strip().lower() != "delete"
                if _want("replace_old") and old and (not keep) and os.path.exists(old) \
                        and os.path.abspath(old) != os.path.abspath(dest):
                    if posix_compat.IS_WINDOWS:
                        from gui import _recycle_to_trash
                        _recycle_to_trash([old])
                    else:
                        posix_compat.trash([old])
                    # 旧版的附属文件一并回收（预览图/元数据）
                    try:
                        od = os.path.dirname(old)
                        ob = os.path.splitext(os.path.basename(old))[0]
                        side = [os.path.join(od, ob + s) for s in
                                (".preview.png", ".preview.jpg", ".preview.webp", ".txt", ".json",
                                 ".civitai.info", ".cft.json", _COMMENTS_SIDECAR_SUFFIX)
                                if os.path.exists(os.path.join(od, ob + s))]
                        if side:
                            if posix_compat.IS_WINDOWS:
                                _recycle_to_trash(side)
                            else:
                                posix_compat.trash(side)
                    except Exception as e:
                        self._note_postprocess_error(task, "replace_old_sidecars", e)
                    task.info["replace_old"] = ""
                    try:
                        self.dl.save_tasks()
                    except Exception as e:
                        self._note_postprocess_error(task, "save_tasks", e)
            except Exception as e:
                self._note_postprocess_error(task, "replace_old", e)

            # 5) modelspec 头注入：默认关（config.modelspec_inject）。开了一定记双哈希——
            #    改头就是改字节，不登记 original_sha256 的话，下游校验会把「我们自己的改写」
            #    报成 SHA256 校验失败，扩展端的哈希级去重也会把这份当成没下过的模型。
            if _want("modelspec") and self.cfg.get("modelspec_inject") is True:
                try:
                    self._annotate_modelspec(task, dest)
                except Exception as e:
                    self._note_postprocess_error(task, "modelspec", e)

        except Exception as e:
            self._note_postprocess_error(task, "dl_done", e)
        finally:
            self._cache_history_task(task)
            info = task.info if isinstance(task.info, dict) else {}
            pp = info.get("postprocess")
            if isinstance(pp, dict):
                pp["done"] = True
                pp["finished_at"] = time.time()
            if marker is not None:
                marker["done"] = True
                marker["finished_at"] = time.time()
            try:
                dest = os.path.join(task.dest_dir, task.filename)
                self._journal_update_status(task, "done" if os.path.isfile(dest) else "failed",
                                            "" if os.path.isfile(dest) else "下载完成但目标文件不在原处")
            except Exception:
                pass
            # 收尾完成 = 模型列表与磁盘不一致：置脏位，模型页进入时自动扫一次；落点不可见只警告不搬
            try:
                dest = os.path.join(task.dest_dir, task.filename)
                if os.path.isfile(dest):
                    info["visibility_warning"] = self._task_visibility_warning(dest)
                    self._mark_models_dirty("download")
            except Exception:
                pass
            # 自动化规则：只对首次正常收尾触发；重跑收尾（repair）不重复执行，避免规则反复归档。
            if not repair and not getattr(task, "_automation_fired", False):
                task._automation_fired = True
                try:
                    self._automation_fire("download.completed", self._automation_row_for_task(task))
                except Exception:
                    pass

    def repair_download_postprocess(self, task_id, stages=None):
        """按 task_id 重跑下载收尾（可只跑指定阶段）。

        为什么需要：收尾失败现在会被记录（postprocess_errors），但原先只能靠 verify / images /
        cover 几个入口分头补，且没有「全部补完了」的信号。这里一次重跑并留下完成标记
        （task.info['postprocess_repair'].done），调用方可以等它。
        幂等：元数据重写、封面/视频已存在即跳过、旧版清理只在 replace_old 仍存在时动作。
        """
        tid = str(task_id or "").strip()
        if not tid:
            return {"ok": False, "msg": "task_id 不能为空"}
        task = next((t for t in getattr(self.dl, "tasks", []) if getattr(t, "id", "") == tid), None)
        if task is None:
            row = (getattr(self.dl, "history", {}) or {}).get(tid)
            if not isinstance(row, dict):
                return {"ok": False, "msg": "任务不存在（不在队列也不在历史里）"}
            try:
                task = downloader.DownloadTask.from_dict(row)
            except Exception as e:
                return {"ok": False, "msg": "历史记录无法还原为任务: %s" % str(e)[:120]}
        if getattr(task, "status", "") != downloader.ST_DONE:
            return {"ok": False, "msg": "只有已完成的任务可以重跑收尾（当前 %s）" % task.status}
        dest = os.path.join(task.dest_dir or "", task.filename or "")
        if not task.dest_dir or not os.path.isfile(dest):
            return {"ok": False, "msg": "模型文件不存在，无法重跑收尾: %s" % dest}
        if isinstance(stages, list) and stages:
            bad = [s for s in stages if s not in _POST_STAGES]
            if bad:
                return {"ok": False, "msg": "未知 stage: %s" % ", ".join(map(str, bad)),
                        "hint": "可用: " + "|".join(_POST_STAGES)}
        if not (((task.info or {}).get("meta") or {}).get("info")):
            return {"ok": False,
                    "msg": "任务缺少 C 站元数据（meta.info），收尾无从重跑",
                    "hint": "先用 library/op {op:'verify'} 按哈希补全元数据，或重新下载该版本"}
        task._metadata_started = True
        threading.Thread(target=self._handle_dl_done, args=(task,),
                         kwargs={"stages": stages, "repair": True}, daemon=True).start()
        return {"ok": True, "started": True, "task_id": tid,
                "filename": task.filename,
                "stages": list(stages) if stages else list(_POST_STAGES)}

    # ---------------- 评论/评价归档（下载完成路径：tRPC + API Key，不经浏览器） ----------------
    @staticmethod
    def _comments_source_ids(task):
        """从任务的 info / meta 里取 (model_id, version_id)；取不到就返回 None，绝不猜。"""
        info = (task.info or {}) if isinstance(getattr(task, "info", None), dict) else {}
        meta = info.get("meta") if isinstance(info.get("meta"), dict) else {}
        m = meta.get("info") if isinstance(meta.get("info"), dict) else {}
        v = m.get("version") if isinstance(m.get("version"), dict) else {}
        model_id = info.get("model_id") or m.get("modelId") or m.get("id")
        version_id = info.get("version_id") or m.get("versionId") or v.get("id")
        return model_id, version_id

    def _archive_comments_sidecar(self, task, base):
        """把评论 + 评价写成 `<模型名>_评论.txt`。

        产物名与扩展侧对齐（扩展在归档目录里写 `评论.txt`，桌面端下载是扁平 sidecar，
        必须带模型名前缀才不会互相覆盖）。

        门禁沿用 `requires_civitai_key` 的既有约定：**没有 Key 就一个在线请求都不发** ——
        匿名 tRPC 是「成功地拿到空结果」，落成文件只会被读成「这个模型没人评论」。
        civitai_api 的 tRPC 层不抛错，真抛了也只进 error.log：下载已经完成，
        附属文本缺不缺绝不能改变任务状态。"""
        cfg = self.cfg or {}
        if not str(cfg.get("api_key") or "").strip():
            self.log_error("comments", "未配置 Civitai API Key：跳过评论/评价归档"
                                       "（匿名请求拿不到受限内容，桌面端不发起在线请求）")
            return {"ok": False, "skipped": "no_api_key",
                    "msg": "未配置 Civitai API Key：已跳过评论/评价归档"}
        model_id, version_id = self._comments_source_ids(task)
        if not str(model_id or "").isdigit():
            self.log_error("comments", "任务里没有模型 ID，无法按实体查评论（已跳过，不影响下载）: %s"
                           % os.path.basename(str(getattr(task, "filename", "") or "")))
            return {"ok": False, "skipped": "no_model_id", "msg": "任务缺少模型 ID，已跳过评论归档"}
        try:
            client = self._new_api()          # Key/代理/ssl 校验全部沿用 _new_api
            comments = client.fetch_comments(model_id)
            reviews = client.fetch_reviews(model_id, version_id)
        except Exception as e:
            self.log_error("comments", "取评论/评价失败（已跳过，不影响下载）: %s" % e)
            return {"ok": False, "skipped": "error", "msg": str(e)[:200]}
        status = {"ok": True, "model_id": model_id, "version_id": version_id,
                  "comments": len(comments.get("items") or []),
                  "reviews": len(reviews.get("items") or []),
                  "comment_status": comments.get("status"),
                  "review_status": reviews.get("status")}
        for res, label in ((comments, "评论"), (reviews, "评价")):
            if res.get("status") == "ok" and (res.get("items") or []):
                continue
            self.log_error("comments", "%s归档（%s，模型ID %s）：status=%s，拿到 %d 条，原因: %s"
                           % (label, res.get("procedure") or "?", model_id, res.get("status"),
                              len(res.get("items") or []), res.get("error") or "接口无错误详情"))
        path = base + _COMMENTS_SIDECAR_SUFFIX
        # 与补帧/封面同一道守卫：sidecar 目标本身是链接/junction 时拒绝，别顺着写到模型目录外
        if _is_reparse_path(path):
            status.update({"ok": False, "skipped": "reparse",
                           "msg": "评论文件目标是符号链接/junction，已拒绝写入"})
            self.log_error("comments", "%s: %s" % (status["msg"], path))
            return status
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(civitai_api.build_comments_document(comments, reviews, model_id, version_id))
        except Exception as e:
            status.update({"ok": False, "skipped": "write_error", "msg": str(e)[:200]})
            self.log_error("comments", "评论文件写入失败（不影响下载）: %s" % e)
            return status
        status["path"] = path
        try:
            if isinstance(task.info, dict):
                task.info["comments_archive"] = status
        except Exception:
            pass
        return status

    _GALLERY_TOTAL_BUDGET_S = 3600
    """一次社区 Gallery 归档的总墙钟预算（秒）：200 条图片/视频在慢代理下也够用；
    超预算的条目在清单里记 timeout，下次重跑收尾（postprocess repair）会补。"""

    _GALLERY_GATE = threading.Semaphore(2)
    """同时最多跑 2 个社区 Gallery 归档：一批下载同时完成多个任务时，不加闸会让几十个线程
    一起抓「20 作者 × 10 条」，把代理与磁盘 IO 打满、拖慢还在进行的模型下载。"""

    def _archive_gallery_sidecar(self, task, base, repair=False):
        """下载完成后抓取社区 Gallery 精选（前 N 个不同作者各取 M 条，图片+视频，NSFW 全留）。

        产物：`<主干>_gallery_001.jpg` / `<主干>_gallery_001.mp4` … + `<主干>_gallery.json` 清单。
        尽力而为：没 Key / 没模型 ID / 接口失败 / 下载失败只写 error.log 与清单状态，绝不影响下载任务。
        默认后台线程执行（与视频原片同一套路），repair=True 时同步跑完再返回。
        """
        cfg = self.cfg or {}
        if not str(cfg.get("api_key") or "").strip():
            self.log_error("gallery", "未配置 Civitai API Key：跳过社区 Gallery 归档")
            return {"ok": False, "skipped": "no_api_key",
                    "msg": "未配置 Civitai API Key：已跳过社区 Gallery 归档"}
        model_id, version_id = self._comments_source_ids(task)
        if not str(model_id or "").isdigit():
            self.log_error("gallery", "任务里没有模型 ID，无法抓取社区 Gallery（已跳过，不影响下载）: %s"
                           % os.path.basename(str(getattr(task, "filename", "") or "")))
            return {"ok": False, "skipped": "no_model_id", "msg": "任务缺少模型 ID，已跳过社区 Gallery 归档"}

        def _run():
            try:
                with self._GALLERY_GATE:
                    stats = self._gallery_archive_run(task, base, model_id, version_id)
                self._note_media_stats(task, "gallery", stats)
            except Exception as e:
                self._note_postprocess_error(task, "gallery", e)

        if repair:
            _run()
            return {"ok": True, "started": True, "sync": True}
        threading.Thread(target=_run, daemon=True).start()
        return {"ok": True, "started": True}

    def _gallery_index_path(self):
        return os.path.join(config.APP_DIR, "gallery_archive_index.json")

    def _gallery_archive_index(self):
        """跨模型 Gallery 去重索引（懒建；首次从已有 `_gallery.json` 补种）。"""
        lock = getattr(self, "_gallery_index_lock", None)
        if lock is None:
            lock = threading.RLock()
            self._gallery_index_lock = lock
        with lock:
            idx = getattr(self, "_gallery_index", None)
            if idx is not None:
                return idx
            import gallery_archive
            idx = gallery_archive.load_index(self._gallery_index_path())
            seeded = False
            for root in self._models_roots():
                for manifest in _gallery_manifest_files(root):
                    if gallery_archive.seed_index_from_manifest(idx, manifest):
                        seeded = True
            self._gallery_index = idx
            if seeded:
                gallery_archive.save_index(self._gallery_index_path(), idx)
            return idx

    def _gallery_archive_run(self, task, base, model_id, version_id, progress=None, cancel=None):
        """社区 Gallery 归档执行体：抓取 → 并行分段下载/去重（同窝）→ 写 `<主干>_gallery.json`。"""
        import gallery_archive
        import gallery_download
        cfg = self.cfg or {}
        stats = {"total": 0, "downloaded": 0, "exists": 0, "failed": 0, "skipped": 0,
                 "downscaled": 0, "duplicate": 0, "authors": 0, "msg": ""}
        target_dir = os.path.dirname(os.path.abspath(base))
        if not _fill_root_writable(target_dir):
            stats["msg"] = "模型目录不可写，或是指向别处的链接，已跳过社区 Gallery"
            self.log_error("gallery", "%s: %s" % (stats["msg"], target_dir))
            return stats
        manifest_path = base + gallery_archive.MANIFEST_SUFFIX
        if _is_reparse_path(manifest_path) or os.path.islink(manifest_path):
            stats["msg"] = "Gallery 清单目标是符号链接/junction，已拒绝写入"
            self.log_error("gallery", "%s: %s" % (stats["msg"], manifest_path))
            return stats
        try:
            top_authors = max(1, min(100, int(cfg.get("gallery_top_authors", 20) or 20)))
            per_author = max(1, min(50, int(cfg.get("gallery_per_author", 10) or 10)))
        except (TypeError, ValueError, OverflowError):
            top_authors, per_author = 20, 10
        include_videos = cfg.get("gallery_include_videos", True) is not False
        browsing_level = (gallery_archive.BROWSING_LEVEL_ALL
                          if cfg.get("gallery_nsfw_all", True) is not False else 3)
        try:
            client = self._new_api()
            gallery = gallery_archive.fetch_gallery(
                client, model_id, version_id, top_authors=top_authors, per_author=per_author,
                browsing_level=browsing_level, include_videos=include_videos,
                site_base=self._site_base(),
                client_factory=lambda: self._new_api(),
                author_workers=_gallery_meta_workers(cfg))
        except Exception as e:
            self.log_error("gallery", "抓取社区 Gallery 失败（已跳过，不影响下载）: %s" % e)
            stats["msg"] = "抓取社区 Gallery 失败：%s" % str(e)[:120]
            return stats
        stats["authors"] = len(gallery.get("authors") or [])
        stats["total"] = len(gallery.get("items") or [])
        if gallery.get("status") != "ok":
            self.log_error("gallery", "社区 Gallery 接口（%s，模型ID %s）：status=%s，原因: %s"
                           % (gallery_archive.PROCEDURE, model_id, gallery.get("status"),
                              gallery.get("error") or "接口无错误详情"))
            stats["msg"] = "社区 Gallery 接口未返回数据（%s）" % (gallery.get("status") or "error")
            return stats
        proxy = cfg.get("proxy_address") if cfg.get("proxy_enabled") else None
        verify = cfg.get("ssl_verify", True)
        trunk = os.path.basename(base)
        started = time.monotonic()
        deadline = started + self._GALLERY_TOTAL_BUDGET_S
        entries = []
        for item in gallery.get("items") or []:
            index = int(item.get("index") or (len(entries) + 1))
            kind = item.get("type") or "image"
            dest = os.path.join(target_dir,
                                gallery_archive.gallery_filename(trunk, index, item.get("ext")))
            entry = dict(item)
            entry["file"] = os.path.basename(dest)
            entry["status"] = "pending"
            entry["error"] = ""
            entries.append(entry)

        index_data = self._gallery_archive_index()
        index_lock = self._gallery_index_lock
        dirty = [False]
        fetcher = gallery_download.get_fetcher(_gallery_download_connections(cfg))
        opener = civitai_api.build_opener(proxy, verify)

        def record(entry, dest):
            try:
                size = os.path.getsize(dest)
            except OSError:
                size = 0
            if size <= 0:
                return
            with index_lock:
                gallery_archive.index_record(index_data, entry, dest, size)
            dirty[0] = True

        def link_existing(src, dst):
            try:
                os.link(src, dst)
                return True
            except OSError:
                pass
            try:
                shutil.copy2(src, dst)
                return True
            except OSError:
                return False

        def drop_tmp(dest):
            try:
                if os.path.isfile(dest + ".tmp"):
                    os.unlink(dest + ".tmp")
            except OSError:
                pass

        def drop_file(path):
            try:
                os.unlink(path)
            except OSError:
                pass

        def image_file_ok(path):
            from gui import _is_image_bytes
            try:
                with open(path, "rb") as fh:
                    return _is_image_bytes(fh.read(32))
            except OSError:
                return False

        def process(entry, dest):
            if cancel is not None and cancel.is_set():
                return "skipped", "已取消"
            if os.path.isfile(dest) and os.path.getsize(dest) > 0:
                record(entry, dest)
                drop_tmp(dest)
                return "exists", ""
            if _is_reparse_path(dest) or os.path.islink(dest):
                return "skipped", "落点是指向别处的链接，未跟随"
            left = deadline - time.monotonic()
            if left <= 1:
                return "timeout", "超出总时限 %ds，未下载" % int(self._GALLERY_TOTAL_BUDGET_S)
            kind = entry.get("type") or "image"
            enough, note = _fill_free_space_ok(
                target_dir, cfg, "video" if kind == "video" else "image")
            if not enough:
                return "skipped", note
            with index_lock:
                hit = gallery_archive.index_lookup(index_data, entry)
            if hit:
                src = str(hit.get("path") or "")
                if src and os.path.normcase(os.path.abspath(src)) != os.path.normcase(os.path.abspath(dest)):
                    if link_existing(src, dest):
                        record(entry, dest)
                        drop_tmp(dest)
                        return "duplicate", ""
            if kind == "video":
                cap = _video_cap_bytes(cfg)
                res = fetcher.fetch(
                    opener, entry["url"], dest,
                    headers={"User-Agent": gallery_download.UA, "Referer": "https://civitai.com/"},
                    max_bytes=cap, deadline=deadline, cancel=cancel,
                    size_hint=int(entry.get("size") or 0),
                    fallback=lambda: _download_video(
                        entry["url"], dest, timeout=min(30, max(5, int(left))),
                        proxy=proxy, verify=verify, max_bytes=cap, deadline=deadline,
                        cancel=cancel))
                if res.get("ok"):
                    record(entry, dest)
                    return "downloaded", ""
                if res.get("reason") == "canceled":
                    return "skipped", "已取消"
                return "failed", ("视频下载失败（可能超过单条上限 %dMB）"
                                  % max(1, cap // (1024 * 1024)))
            img_cap = _image_cap_bytes(cfg)

            def fetch_image_single(url, timeout, meta):
                ok = _download_image_limited(
                    url, dest, timeout=timeout, proxy=proxy, verify=verify,
                    max_bytes=img_cap, deadline=deadline, meta=meta, cancel=cancel)
                if ok or (cancel is not None and cancel.is_set()):
                    return ok
                if (meta.get("reason") or "error") != "error":
                    return ok
                if deadline is not None and time.monotonic() > deadline - 3:
                    return ok
                time.sleep(0.6)
                if cancel is not None and cancel.is_set():
                    return False
                return _download_image_limited(
                    url, dest, timeout=timeout, proxy=proxy, verify=verify,
                    max_bytes=img_cap, deadline=deadline, meta=meta, cancel=cancel)

            def fetch_image(url, size_hint):
                meta = {}
                res = fetcher.fetch(
                    opener, url, dest,
                    headers={"User-Agent": gallery_download.UA, "Referer": "https://civitai.com/"},
                    max_bytes=img_cap, deadline=deadline, cancel=cancel, size_hint=size_hint,
                    fallback=lambda: fetch_image_single(
                        url, min(20, max(5, int(left))), meta))
                return res, meta

            res, meta = fetch_image(entry["url"], int(entry.get("size") or 0))
            if res.get("ok"):
                if int(res.get("segments") or 1) > 1 and not image_file_ok(dest):
                    drop_file(dest)
                    return "failed", "分段下载内容不是图片（已丢弃）"
                record(entry, dest)
                return "downloaded", ""
            if res.get("reason") == "canceled":
                return "skipped", "已取消"
            if res.get("reason") == "too_large" or meta.get("reason") == "too_large":
                tier_url = _image_display_fallback(entry["url"], cfg)
                if tier_url and tier_url != entry["url"]:
                    res2, _meta2 = fetch_image(tier_url, 0)
                    if res2.get("ok"):
                        if int(res2.get("segments") or 1) > 1 and not image_file_ok(dest):
                            drop_file(dest)
                            return "failed", "显示档内容不是图片（已丢弃）"
                        record(entry, dest)
                        return "downscaled", ""
                    if res2.get("reason") == "canceled":
                        return "skipped", "已取消"
                    return "failed", "原图超过体积上限，显示档也没取到"
                return "failed", "原图超过体积上限，且无法改用显示档"
            return "failed", _image_download_note(meta, cfg)

        workers = _gallery_download_workers(cfg)
        total_items = len(entries)
        done_items = 0

        def report(entry):
            nonlocal done_items
            done_items += 1
            if progress is not None:
                try:
                    progress(done_items, total_items, entry.get("file") or "")
                except Exception:
                    pass

        if total_items and workers > 1:
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(
                    max_workers=min(workers, total_items),
                    thread_name_prefix="cft-gallery") as pool:
                pending = {pool.submit(process, entry,
                                       os.path.join(target_dir, entry["file"])): entry
                           for entry in entries}
                for fut in concurrent.futures.as_completed(pending):
                    entry = pending[fut]
                    try:
                        entry["status"], entry["error"] = fut.result()
                    except Exception as exc:
                        entry["status"], entry["error"] = "failed", str(exc)[:120]
                    report(entry)
        else:
            for entry in entries:
                try:
                    entry["status"], entry["error"] = process(
                        entry, os.path.join(target_dir, entry["file"]))
                except Exception as exc:
                    entry["status"], entry["error"] = "failed", str(exc)[:120]
                report(entry)

        for entry in entries:
            status = entry.get("status")
            if status in ("downloaded", "downscaled", "exists", "duplicate"):
                stats[status] += 1
            elif status in ("skipped", "timeout"):
                stats["skipped"] += 1
            else:
                stats["failed"] += 1
        if dirty[0]:
            with index_lock:
                gallery_archive.save_index(self._gallery_index_path(), index_data)
        if cancel is not None and cancel.is_set():
            stats["msg"] = "已取消（本轮未写清单，下次补抓从缺失条目继续）"
            return stats
        manifest = gallery_archive.build_manifest(
            model_id, version_id, authors=gallery.get("authors") or [], items=entries,
            top_authors=top_authors, per_author=per_author, browsing_level=browsing_level,
            include_videos=include_videos, status="ok", error=gallery.get("error") or "")
        try:
            config._save_json_atomic(manifest_path, manifest)
        except Exception as e:
            self.log_error("gallery", "Gallery 清单写入失败（不影响下载）: %s" % e)
        if stats["failed"]:
            self.log_error("gallery", "社区 Gallery 归档（模型ID %s）：%d 条失败 / %d 条成功 / "
                           "%d 条去重 / %d 条已存在 / %d 条跳过"
                           % (model_id, stats["failed"], stats["downloaded"], stats["duplicate"],
                              stats["exists"], stats["skipped"]))
        stats["msg"] = ("社区 Gallery：%d 位作者，%d 条（新落 %d，去重 %d，显示档 %d，已有 %d，跳过 %d，失败 %d）"
                        % (stats["authors"], stats["total"], stats["downloaded"], stats["duplicate"],
                           stats["downscaled"], stats["exists"], stats["skipped"], stats["failed"]))
        return stats

    # ===== 社区 Gallery 补抓（旧模型缺 _gallery.json 时补抓） =====

    def _gallery_backfill_registry(self):
        reg = getattr(self, "_gallery_backfill", None)
        if reg is None:
            reg = {"lock": threading.Lock(), "running": False, "cancel": threading.Event(),
                   "state": {"running": False, "total": 0, "done": 0, "succeeded": 0, "failed": 0,
                             "skipped": 0, "current": "", "detail": "", "msg": "", "results": [],
                             "started_at": 0.0}}
            self._gallery_backfill = reg
        return reg

    @staticmethod
    def _gallery_model_ids(path, row=None):
        """从扫描行 / .civitai.info / .json 侧车解析 (model_id, version_id)；取不到返回 ("", "")。"""
        row = row if isinstance(row, dict) else {}
        mid = str(row.get("modelId") or "").strip()
        vid = str(row.get("verId") or "").strip()
        if mid.isdigit():
            return mid, vid
        base = os.path.splitext(str(path or ""))[0]
        for suffix in (".civitai.info", ".json", ".info.json"):
            fp = base + suffix
            if not os.path.isfile(fp):
                continue
            try:
                with open(fp, "r", encoding="utf-8-sig") as fh:
                    data = json.load(fh)
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            m = data.get("modelId") or data.get("model_id")
            if not m and not isinstance(data.get("version"), dict):
                m = data.get("id")
            if not m and isinstance(data.get("model"), dict):
                m = data["model"].get("id")
            v = data.get("versionId") or data.get("version_id")
            if not v and isinstance(data.get("version"), dict):
                v = data["version"].get("id")
            if str(m or "").isdigit():
                return str(m), str(v or "")
        return "", ""

    @staticmethod
    def _gallery_sidecar_count(base):
        """模型同窝已落盘的 Gallery 媒体文件数（不含清单）。"""
        directory = os.path.dirname(base) or "."
        prefix = os.path.basename(base) + "_gallery_"
        count = 0
        try:
            for name in os.listdir(directory):
                if name.startswith(prefix) and not name.endswith(".json"):
                    count += 1
        except OSError:
            return 0
        return count

    def gallery_backfill_scan(self):
        """列出本地缺社区 Gallery 归档的模型（只读，不发起网络请求）。"""
        rows = self._scan_rows_payload()
        items = []
        for row in rows:
            path = str(row.get("path") or "")
            if not path or not os.path.isfile(path):
                continue
            base = os.path.splitext(path)[0]
            manifest = base + "_gallery.json"
            has_manifest = os.path.isfile(manifest)
            files = self._gallery_sidecar_count(base)
            if has_manifest and files > 0:
                continue
            mid, vid = self._gallery_model_ids(path, row)
            items.append({"path": path, "name": row.get("name") or os.path.basename(path),
                          "model_id": mid, "version_id": vid, "has_manifest": has_manifest,
                          "gallery_files": files, "has_ids": bool(mid)})
        return json.dumps({"ok": True, "total": len(rows), "missing": len(items),
                           "with_ids": sum(1 for x in items if x["has_ids"]),
                           "items": items[:2000]}, ensure_ascii=False)

    def gallery_backfill_start(self, paths=None, limit=0):
        """后台批量补抓社区 Gallery（缺 _gallery.json 的旧模型）；立即返回启动结果。"""
        if not str((self.cfg or {}).get("api_key") or "").strip():
            return json.dumps({"ok": False, "msg": "未配置 Civitai API Key：无法补抓社区 Gallery"},
                              ensure_ascii=False)
        reg = self._gallery_backfill_registry()
        with reg["lock"]:
            if reg["running"]:
                return json.dumps({"ok": False, "msg": "社区 Gallery 补抓已在进行"}, ensure_ascii=False)
            rows = self._scan_rows_payload()
            wanted = None
            if isinstance(paths, (list, tuple)) and paths:
                wanted = {os.path.normcase(os.path.abspath(str(p)))
                          for p in paths if str(p or "").strip()}
            targets = []
            skipped_no_id = 0
            for row in rows:
                path = str(row.get("path") or "")
                if not path or not os.path.isfile(path):
                    continue
                key = os.path.normcase(os.path.abspath(path))
                if wanted is not None and key not in wanted:
                    continue
                base = os.path.splitext(path)[0]
                if os.path.isfile(base + "_gallery.json") and self._gallery_sidecar_count(base) > 0:
                    continue
                mid, vid = self._gallery_model_ids(path, row)
                if not mid:
                    skipped_no_id += 1
                    continue
                targets.append((path, mid, vid))
            try:
                limit = int(limit or 0)
            except (TypeError, ValueError):
                limit = 0
            if limit > 0:
                targets = targets[:limit]
            if not targets:
                return json.dumps({"ok": False, "skipped_no_id": skipped_no_id,
                                   "msg": "没有需要补抓的模型（都已有 Gallery 归档或缺少模型 ID）"},
                                  ensure_ascii=False)
            reg["running"] = True
            reg["cancel"].clear()
            st = reg["state"]
            st.update({"running": True, "total": len(targets), "done": 0, "succeeded": 0, "failed": 0,
                       "skipped": 0, "current": "", "detail": "", "msg": "准备补抓社区 Gallery…",
                       "results": [], "started_at": time.time()})

        def work():
            try:
                for idx, (path, mid, vid) in enumerate(targets, 1):
                    if reg["cancel"].is_set():
                        st["msg"] = "已取消（完成 %d/%d）" % (idx - 1, len(targets))
                        break
                    base = os.path.splitext(path)[0]
                    name = os.path.basename(path)
                    st["current"] = name
                    st["detail"] = ""
                    st["msg"] = "补抓 %d/%d：%s" % (idx, len(targets), name)

                    def on_progress(done_items, total_items, _name=""):
                        st["detail"] = "%d/%d 条" % (done_items, total_items)

                    try:
                        with self._GALLERY_GATE:
                            stats = self._gallery_archive_run(None, base, mid, vid,
                                                              progress=on_progress,
                                                              cancel=reg["cancel"])
                        if reg["cancel"].is_set() and not os.path.isfile(base + "_gallery.json"):
                            st["msg"] = "已取消（完成 %d/%d）" % (idx - 1, len(targets))
                            break
                        landed = (int(stats.get("downloaded") or 0)
                                  + int(stats.get("downscaled") or 0)
                                  + int(stats.get("exists") or 0)
                                  + int(stats.get("duplicate") or 0))
                        ok = (os.path.isfile(base + "_gallery.json")
                              and int(stats.get("total") or 0) > 0 and landed > 0)
                        if ok:
                            st["succeeded"] += 1
                        else:
                            st["failed"] += 1
                        st["results"].append({
                            "path": path, "name": name, "ok": ok,
                            "total": int(stats.get("total") or 0),
                            "downloaded": int(stats.get("downloaded") or 0),
                            "duplicate": int(stats.get("duplicate") or 0),
                            "exists": int(stats.get("exists") or 0),
                            "failed": int(stats.get("failed") or 0),
                            "skipped": int(stats.get("skipped") or 0),
                            "msg": str(stats.get("msg") or "")[:200]})
                    except Exception as exc:
                        st["failed"] += 1
                        st["results"].append({"path": path, "name": name, "ok": False,
                                              "msg": str(exc)[:200]})
                    if len(st["results"]) > 200:
                        st["results"] = st["results"][-200:]
                    st["done"] = idx
                    st["detail"] = ""
                    if idx < len(targets) and not reg["cancel"].is_set():
                        time.sleep(0.4)
                else:
                    st["msg"] = "补抓完成：成功 %d · 失败 %d" % (st["succeeded"], st["failed"])
            finally:
                st["running"] = False
                st["current"] = ""
                st["detail"] = ""
                reg["running"] = False

        threading.Thread(target=work, daemon=True).start()
        return json.dumps({"ok": True, "started": True, "total": len(targets),
                           "skipped_no_id": skipped_no_id}, ensure_ascii=False)

    def gallery_backfill_state(self):
        reg = self._gallery_backfill_registry()
        st = dict(reg["state"])
        st["results"] = list(st.get("results") or [])[-50:]
        return json.dumps({"ok": True, **st}, ensure_ascii=False)

    def gallery_backfill_cancel(self):
        reg = self._gallery_backfill_registry()
        reg["cancel"].set()
        return json.dumps({"ok": True, "msg": "已请求停止补抓"}, ensure_ascii=False)

    @requires_civitai_key("json")
    def fetch_model_comments(self, model_id, version_id=""):
        """按需取一个模型的评论/评价文本（前端与扩展都能经 /api/rpc 调；与下载归档同一通道）。

        只读接口：不写盘、不动任务。返回 json —— `{ok, text, comments, reviews,
        comment_status, review_status, msg}`；措辞按 docs §2.2 分「拿到 N 条 / 返回 null=没有评论区 /
        拿不到受限内容」三种情况。没有 Key 时装饰器直接拦下（requires_civitai_key），不会出网。"""
        mid = str(model_id or "").strip()
        if not mid.isdigit():
            return json.dumps({"ok": False, "msg": "模型 ID 无效，未发起在线请求"}, ensure_ascii=False)
        try:
            client = self._new_api()
            comments = client.fetch_comments(mid)
            reviews = client.fetch_reviews(mid, str(version_id or "").strip())
        except Exception as e:
            self.log_error("comments", "取评论/评价失败: %s" % e)
            return json.dumps({"ok": False, "msg": str(e)[:200]}, ensure_ascii=False)
        text = civitai_api.build_comments_document(comments, reviews, mid, version_id or "")
        return json.dumps({"ok": True, "text": text,
                           "comments": len(comments.get("items") or []),
                           "reviews": len(reviews.get("items") or []),
                           "comment_status": comments.get("status"),
                           "review_status": reviews.get("status"),
                           "msg": "" if (comments.get("items") or reviews.get("items")) else
                                ("接口未返回可保存的内容（%s / %s）"
                                 % (comments.get("status"), reviews.get("status")))},
                          ensure_ascii=False)

    def move_file_to(self, path, dest_dir):
        """把模型（含 json/预览图等附属）移动到目标文件夹，并更新任务持久化"""
        path = (path or "").strip()
        dest_dir = (dest_dir or "").strip()
        if not path or not os.path.isfile(path):
            return {"ok": False, "msg": "文件不存在"}
        if not os.path.isdir(dest_dir):
            return {"ok": False, "msg": "目标目录无效"}
        if os.path.abspath(os.path.dirname(path)) == os.path.abspath(dest_dir):
            return {"ok": True, "msg": "文件已在目标目录"}
        tasks=getattr(getattr(self,'dl',None),'tasks',[])
        for task in tasks if isinstance(tasks,(list,tuple)) else []:
            if (task.status==downloader.ST_DOWNLOADING or (isinstance(getattr(self.dl,'_active_ids',None),set) and task.id in self.dl._active_ids)) and task.filename==os.path.basename(path) and os.path.normcase(os.path.abspath(task.dest_dir or ''))==os.path.normcase(os.path.abspath(os.path.dirname(path))):
                return {"ok":False,"msg":"该模型正在下载，请先暂停再移动"}
        base = os.path.splitext(os.path.basename(path))[0]
        src_dir = os.path.dirname(path)
        candidates = [path] + [os.path.join(src_dir,base+suffix) for suffix in
                               model_manager._SIDE_EXTS+(".images", _COMMENTS_SIDECAR_SUFFIX)]
        # 摊平后的示例帧（`<主干>_image_NN.*` / `<主干>_video_NN.*`）躺在窝里、不在任何子目录里，
        # 上面那串「主干+后缀」拼不出它们：不显式收进来，移动模型会把示例图丢在原地。
        candidates += [fp for fp, _k, _i in example_media.collect(path)]
        # 社区 Gallery 产物（`<主干>_gallery.json` / `<主干>_gallery_NNN.*`）同样跟着模型走。
        import gallery_archive
        candidates += [fp for fp, _suffix in gallery_archive.collect_sidecars(path)]
        if any(os.path.lexists(os.path.join(dest_dir, os.path.basename(f))) for f in candidates if os.path.lexists(f)):
            return {"ok": False, "msg": "目标存在同名模型或附属文件，请先处理冲突"}
        moved = []
        try:
            for f in candidates:
                if os.path.exists(f):
                    shutil.move(f, os.path.join(dest_dir, os.path.basename(f)))
                    moved.append((f,os.path.join(dest_dir,os.path.basename(f))))
        except Exception as e:
            rollback_errors=[]
            for source,target in reversed(moved):
                try:
                    if os.path.exists(target) and not os.path.exists(source):shutil.move(target,source)
                except Exception:rollback_errors.append(target)
            return {"ok": False, "msg": ("移动失败，部分文件回退失败，请检查原目录与目标目录: " if rollback_errors else "移动失败，已回退已移动文件: ")+str(e)}
        self._relocate_model(path, os.path.join(dest_dir, os.path.basename(path)))
        # 更新任务持久化路径
        try:
            for t in self.dl.tasks:
                if t.dest_dir and os.path.abspath(t.dest_dir) == os.path.abspath(src_dir) \
                        and t.filename == os.path.basename(path):
                    t.dest_dir = dest_dir
            self.dl.save_tasks()
        except Exception:
            pass
        self._mark_models_dirty("move")
        return {"ok": True, "msg": "已移动 %d 个文件到 %s" % (len(moved), dest_dir), "path": os.path.join(dest_dir, os.path.basename(path))}

    # ---------------- 下载目标文件夹（下载页选择 / 设置里预设） ----------------
    def _dest_dir(self):
        """下载落地目录：优先「下载目标文件夹」，否则默认下载目录"""
        t = (self.cfg.get("download_target_dir") or "").strip()
        if t and os.path.isdir(t):
            return t
        return (self.cfg.get("download_dir") or "").strip()

    def open_in_browser(self):
        """用系统浏览器打开同一套界面（浏览器模式/窗口模式都可用；窗口模式可当备用显示器）"""
        try:
            import webbrowser
            port = browser_bridge.port() or browser_bridge.DEFAULT_PORT
            url = "http://127.0.0.1:%d/" % port
            webbrowser.open(url)
            return {"ok": True, "msg": "已在浏览器打开：%s" % url}
        except Exception as e:
            return {"ok": False, "msg": str(e)[:120]}

    def get_download_target(self):
        """当前下载目标文件夹（空 = 默认下载目录）"""
        t = (self.cfg.get("download_target_dir") or "").strip()
        return json.dumps({
            "ok": True,
            "target": t if (t and os.path.isdir(t)) else "",
            "default": self.cfg.get("download_dir") or "",
            "models_root": self.cfg.get("models_dir") or "",
        }, ensure_ascii=False)

    def set_download_target(self, path):
        """设置下载落地文件夹（必须位于模型管理目录内；传空 = 恢复默认下载目录）"""
        p = (path or "").strip()
        if p:
            if not os.path.isdir(p):
                return json.dumps({"ok": False, "msg": "文件夹不存在: %s" % p}, ensure_ascii=False)
            if not self._target_allowed(p):
                return json.dumps({"ok": False, "msg": "请选择模型目录内的文件夹"}, ensure_ascii=False)
        self.cfg["download_target_dir"] = p
        try:
            config.save(self.cfg)
        except Exception:
            pass
        moved = 0
        msg = ("后续下载目标已设为：%s（显式目标优先于自动分流，已有模型不会移动）"
               % (p or "默认下载目录"))
        return json.dumps({"ok": True, "target": p, "msg": msg, "moved": moved}, ensure_ascii=False)

    def _target_allowed(self, p):
        """目标文件夹是否允许（必须在模型管理目录或默认下载目录内，防误设到别处）"""
        if not p:
            return False
        ap = os.path.abspath(p)
        roots = [os.path.abspath(r) for r in (self._models_roots() or [])]
        dl = (self.cfg.get("download_dir") or "").strip()
        if dl:
            roots.append(os.path.abspath(dl))
        return any(ap == r or ap.startswith(r + os.sep) for r in roots if r)

    def set_task_target(self, task_id, path):
        """给**单个**下载任务指定保存文件夹（下载管理列表「保存到」列点选）。

        - 等待中/暂停/失败/已取消：改目标；已有 .part 半成品一并搬过去（断点续传进度不丢）
        - 已完成：把文件（含 json/封面等附属）移动到新文件夹
        - 下载中：先暂停再改（避免下载半途换目录）
        """
        p = (path or "").strip()
        if not p or not os.path.isdir(p):
            return {"ok": False, "msg": "目标文件夹无效"}
        if not self._target_allowed(p):
            return {"ok": False, "msg": "请选择模型目录内的文件夹"}
        t = next((x for x in self.dl.tasks if x.id == task_id), None)
        if t is None:
            return {"ok": False, "msg": "任务不存在（可能已被移除）"}
        was_downloading = False
        if t.status == downloader.ST_DOWNLOADING:
            # 正在下载就自动暂停 → 等下载线程真正停下（_active_ids 清空，避免边写边搬）→ 再改
            # 注意：改完必须自动继续，否则用户会看到「只是换个文件夹，下载却停了」
            was_downloading = True
            try:
                self.dl.pause_task(t)
            except Exception:
                ev = self.dl._pause_events.get(t.id)
                if ev:
                    ev.set()
            for _ in range(60):
                if t.id not in self.dl._active_ids:
                    break
                time.sleep(0.2)
        if os.path.abspath(t.dest_dir or "") == os.path.abspath(p):
            return {"ok": True, "msg": "已在该文件夹"}
        # 标记为「单独指定」：完成时的自动归位不再把它搬回全局目标
        if not isinstance(t.info, dict):
            t.info = {}
        t.info["dest_explicit"] = True
        if t.status == downloader.ST_DONE:
            src = os.path.join(t.dest_dir or "", t.filename)
            if os.path.exists(src):
                r = self.move_file_to(src, p)
                if r.get("ok"):
                    return {"ok": True, "msg": "已移动到 %s" % p}
                return r
            t.dest_dir = p
            try:
                self.dl.save_tasks()
            except Exception:
                pass
            return {"ok": True, "msg": "已更新保存位置（原位置找不到文件，未移动）"}
        # pending / paused / error / canceled：改目标，半成品搬家保证续传
        old = t.dest_dir or ""
        if old:
            part = os.path.join(old, t.filename + ".part")
            if os.path.exists(part):
                try:
                    os.makedirs(p, exist_ok=True)
                    dest_part = os.path.join(p, t.filename + ".part")
                    if not os.path.exists(dest_part):
                        shutil.move(part, dest_part)
                except Exception as e:
                    return {"ok": False, "msg": "半成品搬移失败: %s" % e}
        t.dest_dir = p
        try:
            self.dl.save_tasks()
        except Exception:
            pass
        if was_downloading:
            # 自动继续：整个换目录过程只中断约 1 秒（等下载线程停 → 搬半成品 → 立即续传），用户基本无感
            try:
                self.dl.resume_task(t)
                return {"ok": True, "msg": "已改为 %s，下载已自动继续（断点续传）" % p}
            except Exception as e:
                return {"ok": True, "msg": "已改为 %s（自动继续失败，请手动点继续：%s）" % (p, str(e)[:60])}
        return {"ok": True, "msg": "保存位置已改为 %s" % p}

    # ---------------- 配置 ----------------
    def _model_roots_with_status(self):
        """模型目录候选 + 可达状态：[{"path", "status": "ok"|"unreachable", "error"}]。

        供 scan_models 遍历（不可达根不中断其他根，前端据 roots 显示警告）。"""
        dirs = self.cfg.get("models_dirs") or []
        if not isinstance(dirs, list):
            dirs = [dirs] if dirs else []
        dirs = [path_util.norm_root(d) for d in dirs if str(d) and str(d).strip()]
        legacy = path_util.norm_root(self.cfg.get("models_dir") or "")
        if legacy and legacy not in dirs:
            dirs.insert(0, legacy)
        # 分流产生的文件都在 comfyui_models_root 下：分流开着时必须把它并入扫描，
        # 否则「下载完成自动入库」对这些文件不成立（v2.9.0 的帮助文案也这么承诺）。
        # 分流关着时不并入：手放进 ComfyUI 目录的文件仍按「模型列表看不到」给出可见性警告。
        comfy = path_util.norm_root(str(self.cfg.get("comfyui_models_root") or ""))
        if self.cfg.get("route_by_type") and comfy and os.path.isdir(comfy) and comfy not in dirs:
            dirs.append(comfy)
        # 按类型覆盖的落点目录（route_type_dirs，如 loras → E:\loras）也是模型目录：
        # 不并入扫描，落到那里的模型在资源库/模型管理里就永远看不见。
        import model_routing
        for override in model_routing.normalize_type_dirs(self.cfg.get("route_type_dirs")).values():
            override = path_util.norm_root(override)
            if override and os.path.isdir(override) and override not in dirs:
                dirs.append(override)
        # 去重保序（规范化后），每个候选标注可达状态
        seen, out = set(), []
        for d in dirs:
            if not d or d in seen:
                continue
            seen.add(d)
            if os.path.isdir(d):
                out.append({"path": d, "status": "ok", "error": ""})
            else:
                out.append({"path": d, "status": "unreachable",
                            "error": path_util.NOT_FOUND_ERROR})
        return out

    def check_dir(self, path):
        """设置页连接测试：返回 {"path": path, **path_util.check_reachable(path)}"""
        return {"path": path, **path_util.check_reachable(path)}

    def _models_roots(self):
        """有效的模型管理目录列表（多目录支持：models_dirs + 兼容 models_dir）。

        comfyui_models_root 只要有效就并入，不再以 route_by_type 为门限：用户可能在关闭
        自动分流时手动把文件放进 <root>\\vae、<root>\\controlnet，或把这里选成下载目标；
        不并入的话文件夹选择器会拒绝、模型管理扫描也扫不到。"""
        roots = [r["path"] for r in self._model_roots_with_status() if r.get("status") == "ok"]
        extra = path_util.norm_root(str(self.cfg.get("comfyui_models_root") or ""))
        if extra and os.path.isdir(extra) and extra not in roots:
            roots.append(extra)
        return roots

    def _download_target_state(self):
        """当前全局下载目标 → (路径, 错误文案)。空目标不是错误。"""
        target = (self.cfg.get("download_target_dir") or "").strip()
        if not target:
            return "", ""
        if os.path.isdir(target):
            return target, ""
        return target, "下载目标文件夹不可用：%s（不存在或不是文件夹）" % target

    def detect_comfy_root(self, paths=None):
        """只读识别 ComfyUI models 根目录：候选目录下至少 2 个已知类型子目录。

        引导页用它决定是否询问「下载后按类型自动放进对应目录」。只 stat 一层，不递归、
        不写配置；返回 candidates 便于前端说明为什么没识别出来。"""
        if isinstance(paths, str):
            try:
                paths = json.loads(paths)
            except (TypeError, ValueError):
                paths = [paths]
        if not isinstance(paths, (list, tuple)):
            paths = []
        import model_routing
        markers = set(model_routing.COMFYUI_TYPE_DIRS.values()) | {"unet"}
        candidates = []
        seen = set()
        for raw in paths[:20]:
            root = path_util.norm_root(str(raw or ""))
            if not root or root in seen or not os.path.isdir(root):
                continue
            seen.add(root)
            try:
                entries = {name.lower(): name for name in os.listdir(root)}
            except OSError:
                continue
            hits = sorted(markers & set(entries))
            if hits:
                candidates.append({"root": root, "markers": hits, "score": len(hits)})
        candidates.sort(key=lambda c: (-c["score"], len(c["root"]), c["root"].lower()))
        best = next((c for c in candidates if c["score"] >= 2), None)
        return {"ok": True, "root": best["root"] if best else "",
                "markers": list(best["markers"]) if best else [],
                "candidates": candidates[:10]}

    def _root_of(self, path):
        """返回包含该文件的模型目录根（多目录时定位归属）"""
        roots = self._models_roots() or [path_util.norm_root(self.cfg.get("models_dir") or "")]
        for r in roots:
            if r and path_util.is_within(r, path or ""):
                return r
        return roots[0] if roots else ""

    def download_hud_control(self, action="show"):
        hud = getattr(self, "_download_hud", None)
        if hud is None: return {"ok":False,"msg":"桌面悬浮窗需要 Windows 软件窗口模式；浏览器页面不能置顶桌面"}
        if action == "toggle":
            if hud.window is not None and not hud._hidden_requested:
                hud.hide()
                return {"ok":True,"visible":False}
            result = hud.show()
            return {**result,"visible":bool(result.get("ok"))}
        if action == "hide":
            hud.hide()
            return {"ok":True,"visible":False}
        if action == "show": return hud.show()
        if action == "sync":
            hud.sync()
            return {"ok":True}
        return {"ok":False,"msg":"未知悬浮窗操作"}

    def get_config(self):
        return self.cfg

    def app_state_audit(self):
        """状态文件只读自检：JSON 有效性、.bak 可恢复性与资源库完整性。"""
        try:
            import app_state
            return json.dumps(app_state.audit(), ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "状态自检失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    def app_state_backup(self, dest_path="", include_hash_index=False,
                         include_posters=False, confirm_overwrite=False):
        """导出脱敏状态备份 ZIP；默认不含哈希索引与海报缓存。"""
        try:
            import app_state
            out = app_state.backup(dest_path, bool(include_hash_index),
                                   bool(include_posters), bool(confirm_overwrite))
            return json.dumps(out, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "备份失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    def diagnostics_support_package(self, dest_path=""):
        """生成脱敏诊断包；只读状态与日志，不包含密钥、Cookie 或模型/媒体内容。"""
        try:
            import diagnostics
            return json.dumps(diagnostics.build_support_package(dest_path or None),
                              ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "诊断包生成失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    def diagnostics_support_files(self, limit=10):
        try:
            import diagnostics
            return json.dumps(diagnostics.support_files(limit), ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "items": [], "msg": str(exc)[:200]},
                              ensure_ascii=False)

    def diagnostics_slow_operations(self):
        try:
            import diagnostics
            return json.dumps(diagnostics.slow_report(), ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": str(e)[:200], "items": []},
                              ensure_ascii=False)

    def diagnostics_ops_summary(self, limit=20):
        """运行日志摘要：按 AI / RPC / 自动化分组给出 p50/p95 与最近调用。"""
        try:
            import ops_log
            limit = max(1, min(100, int(limit or 20)))
            return json.dumps({"ok": True, "summary": ops_log.summary(),
                               "recent": ops_log.recent(limit)}, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": str(e)[:200],
                               "summary": {"kinds": []}, "recent": []},
                              ensure_ascii=False)

    def app_state_restore_preview(self, zip_path):
        try:
            import app_state
            return json.dumps(app_state.restore_preview(zip_path), ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "备份预览失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    def app_state_restore(self, zip_path, confirm=False, keep_current_secrets=True, names=None):
        """恢复状态：可选按文件恢复；有扫描/下载活动时拒绝；成功后重载配置与资源库连接。"""
        try:
            import app_state
            if getattr(self, "mm_scan_state", {}).get("running") or \
                    getattr(self, "_lib_scan_st", {}).get("running"):
                return json.dumps({"ok": False, "msg": "模型或资源库正在扫描，结束后再恢复"},
                                  ensure_ascii=False)
            active = (downloader.ST_PENDING, downloader.ST_DOWNLOADING,
                      downloader.ST_RETRYING, downloader.ST_PAUSED)
            if any(getattr(task, "status", "") in active
                   for task in list(getattr(self.dl, "tasks", []) or [])):
                return json.dumps({"ok": False, "msg": "有下载任务正在进行，结束后再恢复"},
                                  ensure_ascii=False)
            out = app_state.restore(zip_path, bool(confirm), bool(keep_current_secrets),
                                    names=names)
            if out.get("ok"):
                self.cfg = config.load()
                self.media_lib = None
                self._media_lib_path = ""
                self._model_index_cache = None
                self._workflow_usage_cache = None
                self._workflow_library_cache = None
                self._updates = self._load_updates()
                restored = set(out.get("restored") or [])
                pending = [name for name in ("download_tasks.json", "download_history.json",
                                             "jobs.json")
                           if name in restored]
                if pending:
                    out["restart_required"] = pending
                    out["msg"] = "已恢复；下载队列、历史与作业记录将在下次启动时生效"
            return json.dumps(out, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "恢复失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    def _trash_paths_timed(self, paths, timeout=25, batch=""):
        """移入回收站；超时按失败处理（宁可保留），两条实现都失败时返回 False。"""
        res = {"v": False}

        def _do():
            try:
                from gui import _recycle_to_trash
                res["v"] = bool(_recycle_to_trash(paths))
            except Exception:
                try:
                    res["v"] = bool(posix_compat.trash(paths))
                except Exception:
                    res["v"] = False

        th = threading.Thread(target=_do, daemon=True)
        th.start()
        th.join(timeout)
        ok = bool(res["v"]) if not th.is_alive() else False
        if ok:
            try:
                app_trash.record(config.APP_DIR, paths,
                                 batch=batch or time.strftime("trash-%Y%m%d-%H%M%S"))
            except OSError:
                pass
        return ok

    def _recovery_trash(self, paths):
        """恢复点轮换只走回收站；25 秒未返回按失败处理（宁可保留），绝不直接删除。"""
        return self._trash_paths_timed(paths)

    def _recovery_state(self):
        import app_state
        points = app_state.recovery_points(self.cfg.get("recovery_dir"))
        keep = app_state.clamp_keep(self.cfg.get("recovery_keep"))
        return {
            "ok": True,
            "settings": {
                "enabled": self.cfg.get("recovery_enabled") is True,
                "dir": self.cfg.get("recovery_dir") or "",
                "keep": keep,
                "interval_days": app_state.clamp_interval(
                    self.cfg.get("recovery_interval_days")),
                "last_at": int(self.cfg.get("recovery_last_at") or 0),
            },
            "points": points,
            "plan": app_state.recovery_plan(points.get("items") or [], keep),
            "due": app_state.recovery_due(self.cfg),
        }

    def app_state_recovery_points(self):
        """只读：恢复点设置、目录列表、轮换计划与到期状态。"""
        try:
            return json.dumps(self._recovery_state(), ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "读取恢复点失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    def app_state_recovery_settings(self, recovery_enabled=None, recovery_dir=None,
                                    recovery_keep=None, recovery_interval_days=None):
        """保存恢复点设置；目录必须存在、非链接/junction、可写且不在源码目录内。"""
        try:
            import app_state
            patch = {}
            if recovery_enabled is not None:
                patch["recovery_enabled"] = bool(recovery_enabled)
            if recovery_dir is not None:
                text = str(recovery_dir or "").strip()
                if text:
                    target, reason = app_state.recovery_dir_state(text, check_write=True)
                    if reason:
                        return json.dumps({"ok": False, "msg": reason}, ensure_ascii=False)
                    text = target
                patch["recovery_dir"] = text
            if recovery_keep is not None:
                patch["recovery_keep"] = app_state.clamp_keep(recovery_keep)
            if recovery_interval_days is not None:
                patch["recovery_interval_days"] = app_state.clamp_interval(
                    recovery_interval_days)
            if not patch:
                return json.dumps(self._recovery_state(), ensure_ascii=False)
            self.cfg.update(patch)
            config.normalize_ui_preferences(self.cfg)
            if not config.save(self.cfg):
                return json.dumps({"ok": False, "msg": "恢复点设置写入失败"},
                                  ensure_ascii=False)
            return json.dumps(self._recovery_state(), ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "保存恢复点设置失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    def app_state_recovery_create(self, confirm=False):
        """创建脱敏恢复点（需确认）；成功后按保留数轮换旧恢复点并记录时间。"""
        try:
            import app_state
            target, reason = app_state.recovery_dir_state(
                self.cfg.get("recovery_dir"), check_write=True)
            if reason:
                return json.dumps({"ok": False, "msg": reason}, ensure_ascii=False)
            if not confirm:
                name = time.strftime("CFT-recovery-%Y%m%d-%H%M%S.zip", time.localtime())
                return json.dumps({
                    "ok": False, "need_confirm": True,
                    "path": os.path.join(target, name),
                    "msg": "创建恢复点会写入脱敏状态备份，并按保留数轮换旧恢复点；确认后才执行",
                }, ensure_ascii=False)
            out = app_state.create_recovery(
                target, keep=app_state.clamp_keep(self.cfg.get("recovery_keep")),
                trash_fn=self._recovery_trash)
            if out.get("ok"):
                self.cfg["recovery_last_at"] = int(time.time())
                config.save(self.cfg)
                out["points"] = app_state.recovery_points(target)
            return json.dumps(out, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "创建恢复点失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    def backup_health(self, deep=False):
        """备份与恢复点健康检查；默认只做结构校验，深度哈希需显式请求。只读。"""
        try:
            import backup_health
            out = backup_health.health_report(
                config.APP_DIR, self.cfg.get("recovery_dir") or "", deep=bool(deep))
            return json.dumps(out, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "备份健康检查失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    def app_state_health(self, deep=False):
        """契约名：备份/恢复点健康检查（与 backup_health 同实现）。"""
        return self.backup_health(deep)

    def _recovery_startup_check(self):
        """启动后后台检查：到期才创建一次；失败只记日志，不阻断启动。"""
        try:
            import app_state
            if not app_state.recovery_due(self.cfg).get("due"):
                return
            out = app_state.create_recovery(
                self.cfg.get("recovery_dir"),
                keep=app_state.clamp_keep(self.cfg.get("recovery_keep")),
                trash_fn=self._recovery_trash)
            if out.get("ok"):
                self.cfg["recovery_last_at"] = int(time.time())
                config.save(self.cfg)
            else:
                self.log_error("recovery", "自动恢复点未创建：%s" % out.get("msg", ""))
        except Exception as e:
            try:
                self.log_error("recovery", "自动恢复点失败（已跳过）：%s" % e)
            except Exception:
                pass

    def storage_locations(self):
        """只读存储位置巡检：存在/可写/链接/剩余空间/重复配置；不建目录不写探针。"""
        try:
            import storage_locations as storage_locations_mod
            return storage_locations_mod.inspect(self.cfg or {}, config.APP_DIR)
        except Exception as e:
            return {"ok": False, "msg": "存储位置巡检失败: %s" % e, "items": [], "groups": [],
                    "duplicate_paths": [], "same_volume": [], "unconfigured": [], "warnings": []}

    def storage_report(self, include_usage=True, refresh=False):
        """只读存储占用报告：模型/媒体/缓存/状态/备份 + Top 文件 + 未使用估算。

        缓存 30 秒：统计 1.3TB 模型根和缩略图目录是重 I/O，页面重复打开不该每次重走。
        `refresh=True` 可强制重算（存储中心/设置页的刷新按钮用）。
        """
        cache = getattr(self, "_storage_report_cache", None)
        if cache is None:
            self._storage_report_cache = cache = {}
        cache_key = bool(include_usage)
        now = time.monotonic()
        if not refresh:
            entry = cache.get(cache_key)
            if entry and now - entry[0] < 30.0:
                return entry[1]
        try:
            import collections
            import app_state
            import media_library
            import storage_report as storage_mod

            warnings = []
            rows = [r for r in (getattr(self, "model_rows", []) or []) if isinstance(r, dict)]
            by_type = collections.Counter()
            by_root = collections.Counter()
            model_bytes = 0
            for row in rows:
                try:
                    size = int(row.get("size") or 0)
                except (TypeError, ValueError, OverflowError):
                    size = 0
                model_bytes += size
                by_type[str(row.get("type_filter") or row.get("type") or "unknown")] += size
                try:
                    root = self._root_of(row.get("path") or "")
                except Exception:
                    root = ""
                by_root[root or "未知目录"] += size
            models = {
                "scanned": bool(rows), "count": len(rows), "bytes": model_bytes,
                "by_type": [{"type": key, "bytes": value} for key, value in by_type.most_common()],
                "by_root": [{"root": key, "bytes": value} for key, value in by_root.most_common()],
            }
            if not rows:
                warnings.append("模型库尚未扫描，模型占用未统计")
            if getattr(self, "mm_scan_state", {}).get("running"):
                warnings.append("模型库正在扫描，本次统计可能不完整")

            media = {"available": False, "count": 0, "bytes": 0, "kinds": [], "roots": [],
                     "missing": {"count": 0, "bytes": 0}, "db_bytes": 0}
            media_largest = []
            try:
                if os.path.isfile(media_library.db_path()):
                    lib = self._media_lib()
                    summary = lib.storage_summary()
                    if isinstance(summary, dict) and summary.get("ok"):
                        for key in ("count", "bytes", "kinds", "missing", "db_bytes"):
                            media[key] = summary.get(key, media[key])
                        media["available"] = True
                        root_map = {media_library.root_id(root): root for root in self._media_roots()}
                        media["roots"] = [
                            dict(item, root=root_map.get(item.get("root_id"), ""))
                            for item in (summary.get("roots") or []) if isinstance(item, dict)]
                        media_largest = lib.largest_items(15)
                    else:
                        warnings.append("资源库存储聚合失败")
                else:
                    warnings.append("资源库尚未建立，媒体占用未统计")
            except Exception as e:
                warnings.append("资源库存储读取失败：%s" % str(e)[:120])

            cache_specs = [("媒体海报缓存", os.path.join(config.APP_DIR, "media_posters")),
                           ("原图与生成数据缓存", os.path.join(config.APP_DIR, "gallery_cache"))]
            try:
                thumb = posix_compat.thumb_cache_dir()
            except Exception:
                thumb = ""
            if thumb:
                cache_specs.append(("缩略图缓存（模型封面+媒体）", thumb))
            cache_items = []
            for label, path in cache_specs:
                usage = storage_mod.walk_usage(path, max_seconds=3.0)
                usage["label"] = label
                cache_items.append(usage)
            caches = storage_mod.sum_section(cache_items)
            caches["items"] = cache_items

            state_names = [name for name, _label, _kind in app_state.STATE_FILES]
            state_names += ["model_hash_index.json", "node_packs_baseline.json"]
            state = {"bytes": 0, "files": 0, "items": []}
            for name in dict.fromkeys(state_names):
                path = os.path.join(config.APP_DIR, name)
                if not os.path.isfile(path):
                    continue
                try:
                    size = int(os.path.getsize(path))
                except OSError:
                    continue
                state["bytes"] += size
                state["files"] += 1
                state["items"].append({"name": name, "size": size})
            if media.get("db_bytes"):
                state["bytes"] += int(media["db_bytes"])
                state["files"] += 1
                state["items"].append({"name": "media_library.db", "size": int(media["db_bytes"])})

            backups = {"bytes": 0, "count": 0, "items": []}
            try:
                for name in sorted(os.listdir(config.APP_DIR)):
                    path = os.path.join(config.APP_DIR, name)
                    if not (name.startswith("CFT-state-backup-") and name.endswith(".zip")):
                        continue
                    if not os.path.isfile(path) or app_state._is_reparse(path):
                        continue
                    try:
                        size = int(os.path.getsize(path))
                    except OSError:
                        continue
                    backups["bytes"] += size
                    backups["count"] += 1
                    backups["items"].append({"name": name, "size": size, "kind": "state"})
            except OSError:
                warnings.append("应用目录读取失败，备份统计不完整")
            points = app_state.recovery_points(self.cfg.get("recovery_dir"))
            for item in points.get("items") or []:
                backups["bytes"] += int(item.get("size") or 0)
                backups["count"] += 1
                backups["items"].append({"name": item.get("name"), "size": int(item.get("size") or 0),
                                         "kind": "recovery"})
            if self.cfg.get("recovery_dir") and not points.get("valid"):
                warnings.append("恢复点目录不可用：" + str(points.get("reason") or ""))
            backups["items"].sort(key=lambda item: -int(item.get("size") or 0))
            backups["items"] = backups["items"][:20]

            largest_rows = [dict(row, kind="model", type=row.get("type_filter") or row.get("type") or "")
                            for row in rows]
            largest = storage_mod.top_items(largest_rows + media_largest, 20)

            unused = {"available": False, "count": 0, "bytes": 0, "reliable": False, "notes": []}
            if include_usage and rows:
                try:
                    usage = self._model_usage_data(False, 1)
                    coverage = usage.get("coverage") or {}
                    unused_items = usage.get("unused") or []
                    unused.update({
                        "available": True,
                        "count": len(unused_items),
                        "bytes": sum(int(item.get("size") or 0) for item in unused_items),
                        "reliable": bool(coverage.get("unused_reliable")),
                        "notes": [str(n)[:200] for n in (coverage.get("notes") or [])][:5],
                    })
                except Exception as e:
                    unused["notes"].append("使用画像生成失败：%s" % str(e)[:120])
            elif not rows:
                unused["notes"].append("模型库尚未扫描")

            sections = {"models": models, "media": media, "caches": caches,
                        "state": state, "backups": backups}
            total_bytes = sum(section.get("bytes", 0) for section in sections.values())
            for source in (caches.get("warnings") or []):
                warnings.append(str(source))
            result = json.dumps({
                "ok": True, "generated_at": int(time.time()),
                "totals": {"bytes": total_bytes,
                           "models": model_bytes, "media": int(media.get("bytes") or 0),
                           "caches": int(caches.get("bytes") or 0),
                           "state": int(state["bytes"]), "backups": int(backups["bytes"])},
                "sections": sections, "largest": largest, "unused": unused,
                "warnings": list(dict.fromkeys(warnings)),
            }, ensure_ascii=False)
            self._storage_report_cache[cache_key] = (time.monotonic(), result)
            return result
        except Exception as e:
            return json.dumps({"ok": False, "msg": "存储报告生成失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    def set_window_appearance(self, options=None):
        handler = getattr(self, "_window_appearance_handler", None)
        if handler is None:
            return {"ok": False, "msg": "当前为浏览器模式，标题栏由浏览器管理"}
        options = dict(options or {})
        # Frontend theme changes can be previewed before save; missing theme
        # still follows the persisted startup theme for direct API callers.
        if "theme" not in options and getattr(self, "cfg", None):
            options["theme"] = self.cfg.get("theme")
        return handler(options)

    def get_window_appearance(self):
        controller = getattr(self, "_window_appearance_controller", None)
        return dict(controller.status, maximized=bool(getattr(controller.chrome,"maximized",False))) if controller else {"ok": False, "msg": "当前无原生窗口"}

    def window_control(self, action):
        controller = getattr(self, "_window_appearance_controller", None)
        return controller.control(action) if controller else {"ok": False, "msg": "当前无原生窗口"}

    def window_begin_move(self):
        controller = getattr(self, "_window_appearance_controller", None)
        return controller.begin_move() if controller else {"ok": False, "msg": "当前无原生窗口"}

    def window_resize(self, direction):
        controller=getattr(self,"_window_appearance_controller",None)
        return controller.resize(direction) if controller else {"ok":False,"msg":"当前无原生窗口"}

    def get_local_fonts(self):
        import local_fonts
        try:
            cached=getattr(self,"_local_font_families",None)
            if cached is None: cached=local_fonts.enumerate_fonts();self._local_font_families=cached
            return {"ok":bool(cached),"fonts":cached,"msg":"" if cached else "未能枚举本地字体，使用默认字体"}
        except Exception:
            return {"ok":False,"fonts":[],"msg":"字体列表读取失败，使用默认字体"}

    def get_data_storage_info(self):
        import data_storage
        return {"current":config.APP_DIR,"default":config.INSTALL_DIR,"suggested":str(data_storage.suggested_directory()),
                "warning":config.STORAGE_WARNING,"migrating":getattr(self,"_storage_migrating",False)}

    def pick_data_directory(self):
        return self.pick_dir()

    def migrate_data_storage(self, directory, replace_existing=False):
        import data_storage
        if getattr(self,"_storage_migrating",False): return {"ok":False,"msg":"数据正在迁移，请稍候"}
        if any(t.status in (downloader.ST_PENDING,downloader.ST_DOWNLOADING) for t in self.dl.tasks) or self.dl._active_ids \
           or self.mm_progress.get("running") or self.mm_scan_state.get("running") or self._rp_state.get("running") \
           or getattr(self,"_history_migration_running",False):
            return {"ok":False,"msg":"请先结束下载、扫描、整理和缓存处理；可重启后在未开始任务时迁移"}
        self._storage_migrating=True
        try:
            with self.dl._lock:
                snapshot={"user_config.json":dict(self.cfg),"download_tasks.json":[t.to_dict() for t in self.dl.tasks],
                          "download_history.json":[dict(row) for row in self.dl.history.values()]}
            with data_storage.LOCK:
                result=data_storage.migrate(config.APP_DIR,directory,config.INSTALL_DIR,bool(replace_existing),use_global=bool(getattr(sys,"frozen",False)),snapshot=snapshot)
                if result.get("ok") and result.get("changed"):config.use_data_directory(result["directory"])
            return result
        finally:self._storage_migrating=False

    def save_config(self, new_cfg):
        previous=dict(self.cfg)
        # 真 merge：只更新传入字段，绝不回退未传入的已保存设置
        for k, v in (new_cfg or {}).items():
            self.cfg[k] = v
        # 多目录规范化：去空、去重、保序；空列表时兼容回退 models_dir
        dirs = self.cfg.get("models_dirs") or []
        if not isinstance(dirs, list):
            dirs = [dirs] if dirs else []
        seen, out = set(), []
        for d in dirs:
            d = str(d).strip()
            if d and d not in seen:
                seen.add(d)
                out.append(d)
        self.cfg["models_dirs"] = out
        if not out:
            self.cfg["models_dirs"] = []
        elif self.cfg.get("models_dir") not in out:
            self.cfg["models_dir"] = out[0]
        self.cfg["api_key"] = str(self.cfg.get("api_key") or "").strip()
        config.normalize_ui_preferences(self.cfg)
        ok = config.save(self.cfg)
        if not ok:
            self.cfg.clear();self.cfg.update(previous);return False
        self.api = self._new_api()
        self.dl.cfg = self.cfg
        self._model_index_cache = None
        self._model_index_key = None
        self._model_index_rows = None
        self._comfy_status_cache = None
        self._workflow_usage_cache = None
        hud = getattr(self, '_download_hud', None)
        if hud is not None and any(k in (new_cfg or {}) for k in ('theme','download_hud_theme','download_hud_enabled')):
            try: hud.sync()
            except Exception: pass  # A view failure must never roll back saved download configuration.
        tuning_keys = ("download_auto_tune", "max_concurrent_downloads",
                       "download_connections_per_file")
        if any(k in (new_cfg or {}) for k in tuning_keys):
            self.dl.reconfigure_tuning()
        if self.cfg["max_concurrent_downloads"] > previous.get("max_concurrent_downloads",3):
            self.dl._ensure_workers()
        # 配置版本号：前端每秒轮询的轻量 flags 里带上它，变了才去拉全量配置。
        # 没有它，通过桥/自动化改的配置要等页面刷新才生效（实测：后端已关掉「下载完成询问
        # 移动」，前端 6 秒后仍按旧值弹窗）。
        self._cfg_rev = int(getattr(self, "_cfg_rev", 0)) + 1
        return ok

    def get_ui_flags(self):
        """前端轮询用的小载荷：配置版本号 + 界面判定真正需要的那几个键。

        只回这几项是刻意的：`get_config` 是全量配置（含长列表），每秒拉一次太贵；
        这里只回答「配置变没变、弹窗该不该出现」。
        """
        return {
            "cfg_rev": int(getattr(self, "_cfg_rev", 0)),
            "ask_move_after_download": bool(self.cfg.get("ask_move_after_download", True)),
            "download_target_dir": self.cfg.get("download_target_dir") or "",
            "multi_file_download": self.cfg.get("multi_file_download") or "ask",
            "route_by_type": bool(self.cfg.get("route_by_type")),
            "route_model_group": bool(self.cfg.get("route_model_group", True)),
            "onboarding_done": self.cfg.get("onboarding_done") is True,
            "auto_guides": self.cfg.get("auto_guides", True) is not False,
            "api_key_present": bool(str(self.cfg.get("api_key") or "").strip()),
            "ui_dismiss_rev": int(getattr(self, "_ui_dismiss_rev", 0)),
            "ui_dismiss_at": float(getattr(self, "_ui_dismiss_at", 0) or 0),
            "ui_dismiss_targets": list(getattr(self, "_ui_dismiss_targets", []) or []),
            "ui_overlay_count": len(getattr(self, "_ui_overlays", []) or []),
            "dep_req_rev": int(getattr(self, "_dep_req_rev", 0) or 0),
            "dep_req_at": float(getattr(self, "_dep_req_at", 0) or 0),
        }

    _UI_DISMISS_TARGETS = (
        "all", "guides", "dialogs", "dialog",
        "onboarding", "api_key", "reverse_tutorial",
        "confirm", "file_choice", "move_after_download", "settings_unsaved",
        "restricted", "info", "result", "detail", "media", "about", "image_viewer",
    )

    def dismiss_ui(self, targets=None, permanent=True):
        """关闭界面弹层（AI / 浏览器脚本用）。

        人对新手引导、结果窗、确认框有耐心，AI 没有；一次调用关掉所有挡路的弹层。
        关闭确认框等于「取消」，绝不代替用户点「确定」；file_choice 关闭等于取消本次下载。
        `permanent=True` 只在目标含 onboarding/all/guides 时写入 onboarding_done 与
        auto_guides=false，以后不再自动弹；设置页的手动「新手引导」仍可用。
        """
        if isinstance(targets, str):
            targets = [targets]
        if not isinstance(targets, (list, tuple)) or not targets:
            targets = ["all"]
        picked, seen = [], set()
        for item in targets:
            name = str(item or "").strip()
            if name in self._UI_DISMISS_TARGETS and name not in seen:
                seen.add(name)
                picked.append(name)
        if not picked:
            return {"ok": False, "msg": "targets 必须是 %s 之一"
                    % "|".join(self._UI_DISMISS_TARGETS)}
        needs_persist = bool(permanent) and any(
            name in ("all", "guides", "onboarding") for name in picked)
        if needs_persist:
            if not self.save_config({"onboarding_done": True, "auto_guides": False}):
                return {"ok": False, "msg": "保存引导状态失败"}
        self._ui_dismiss_targets = list(picked)
        self._ui_dismiss_at = time.time()
        self._ui_dismiss_rev = int(getattr(self, "_ui_dismiss_rev", 0)) + 1
        flags = self.get_ui_flags()
        return {
            "ok": True, "dismissed": picked, "permanent": bool(permanent),
            "permanent_applied": needs_persist,
            "onboarding_done": flags["onboarding_done"],
            "auto_guides": flags["auto_guides"],
            "ui_dismiss_rev": flags["ui_dismiss_rev"],
            "overlays": list(getattr(self, "_ui_overlays", []) or []),
        }

    def set_ui_overlays(self, rows=None):
        """前端登记当前可见弹层，供 AI 的 state/blockers 读取；只保留轻量字段。"""
        clean = []
        if isinstance(rows, list):
            for item in rows[:24]:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "").strip()[:40]
                if not name:
                    continue
                clean.append({
                    "name": name,
                    "group": str(item.get("group") or "")[:40],
                    "kind": str(item.get("kind") or "")[:40],
                    "title": str(item.get("title") or "")[:120],
                    "blocking": bool(item.get("blocking", True)),
                })
        self._ui_overlays = clean
        self._ui_overlays_at = time.time()
        return True

    def _resolve_model_path(self, path):
        if not isinstance(path,str) or not path.strip():return ""
        path=os.path.abspath(os.path.normpath(path.strip()))
        aliases=getattr(self,"_model_path_aliases",{})
        seen=set()
        while os.path.normcase(path) in aliases and os.path.normcase(path) not in seen:
            seen.add(os.path.normcase(path));path=aliases[os.path.normcase(path)]
        return path

    def _selected_model_rows(self, paths):
        rows=list(self.model_rows)
        if paths is None:return rows
        selected={os.path.normcase(self._resolve_model_path(p)) for p in paths if isinstance(p,str)}
        return [r for r in rows if os.path.normcase(self._resolve_model_path(r.get("path",""))) in selected]

    def _relocate_model(self, old, new):
        old=os.path.abspath(os.path.normpath(old));new=os.path.abspath(os.path.normpath(new))
        norm=lambda p:os.path.normcase(os.path.abspath(p))
        if norm(old)!=norm(new):
            aliases=getattr(self,"_model_path_aliases",{})
            aliases[norm(old)]=new;self._model_path_aliases=aliases
            # 把旧文件名写进模型旁的对照侧车：重启/换机器后，英文旧名仍能找回本地中文文件。
            if os.path.basename(old) != os.path.basename(new):
                import name_alias
                name_alias.record_rename(old, new)
            # 索引里存的是旧路径/旧名：改名后必须重建，否则依赖面板还按旧名报「本地缺失」。
            self._model_index_cache = None
            self._model_index_key = None
            self._model_index_rows = None
        self.dl.relocate(old,new)
        # Synchronize all cached path users; never rename/move files here.
        seen=set()
        cached_rows=list(getattr(self,"model_rows",[]))+list(getattr(self,"mm_scan_state",{}).get("rows",[]))+list(getattr(self,"rp_rows",[]))
        inventory=getattr(self,"_model_inventory",None)
        if inventory: cached_rows+=list(inventory)
        for row in cached_rows:
            if id(row) in seen:continue
            seen.add(id(row))
            if row.get("path") and norm(row["path"])==norm(old):
                row["path"]=new
                if "name" in row:row["name"]=os.path.basename(new)
                if row.get("status")=="失败":row["status"]="等待";row["model"]=""
        updates=getattr(self,"_updates",None)
        if isinstance(updates,dict):
            items=updates.get("items") or {};moved=[key for key in list(items) if norm(key)==norm(old)]
            for key in moved:
                prior=items.pop(key);items[new]={**prior,**items.get(new,{})}
            if moved:self._save_updates(updates)
        favorites=getattr(self,'cfg',{}).get('model_favorites') or []
        updated=[new if norm(p)==norm(old) else p for p in favorites if isinstance(p,str)]
        if updated!=favorites:self.cfg['model_favorites']=updated;config.save(self.cfg)

    def toggle_model_favorite(self, path):
        if not isinstance(path,str) or not path:return {'ok':False,'msg':'模型路径无效'}
        favorites=list(self.cfg.get('model_favorites') or [])
        norm=lambda p:os.path.normcase(os.path.abspath(p))
        found=any(norm(p)==norm(path) for p in favorites)
        updated=[p for p in favorites if norm(p)!=norm(path)] if found else favorites+[path]
        old=self.cfg.get('model_favorites',[]);self.cfg['model_favorites']=updated
        if not config.save(self.cfg):self.cfg['model_favorites']=old;return {'ok':False,'msg':'收藏保存失败'}
        return {'ok':True,'favorites':updated,'favorite':not found}

    def clear_gallery_cache(self):
        import image_gallery
        try:
            count=image_gallery.clear_cache();self._gallery_metadata_cache={};self._gallery_detail_cache.clear() if hasattr(self,'_gallery_detail_cache') else None
            return {'ok':True,'msg':'已清理 '+str(count)+' 个缓存文件'}
        except Exception:return {'ok':False,'msg':'清理失败，请检查目录权限'}

    def open_gallery_resource(self, resource):
        import image_gallery
        if not isinstance(resource, dict): return {'ok':False,'msg':'资源信息无效'}
        from urllib.parse import urlsplit, parse_qs
        mid, vid = image_gallery.resource_ids(resource)
        rows = getattr(self, 'model_rows', [])
        if not mid and vid:
            ids = {str(r.get('modelId') or '') for r in rows if str(r.get('verId') or (r.get('info') or {}).get('versionId') or '') == str(vid)}
            ids = {v for v in ids if v.isdigit() and int(v)>0}
            if len(ids)==1: mid=ids.pop()
        name=str(resource.get('modelName') or resource.get('name') or '')[:300]
        if not mid and name:
            target=os.path.splitext(os.path.basename(name.replace('\\','/')))[0].casefold()
            matches=[r for r in rows if os.path.splitext(os.path.basename(r.get('name','')))[0].casefold()==target]
            ids={str(r.get('modelId') or (r.get('info') or {}).get('modelId') or '') for r in matches}
            ids={v for v in ids if v.isdigit() and int(v)>0}
            if len(ids)==1: mid=ids.pop()
        if (not str(mid or '').isdigit() or int(mid)<=0) and not vid:
            return {'ok':False,'msg':'来源缺少可解析的模型/版本 ID 或模型地址，无法直达；不会猜测或按 ID 搜索'}
        site=str(self.cfg.get('site_domain') or 'civitai.red').strip().rstrip('/')
        if '://' not in site: site='https://'+site
        parsed=urlsplit(site)
        if parsed.scheme not in ('https','http') or not parsed.hostname or parsed.username or parsed.password:
            return {'ok':False,'msg':'设置中的 C站网址无效，请先修正站点设置'}
        base=parsed.scheme+'://'+parsed.netloc
        if str(mid or '').isdigit() and int(mid)>0:
            url=base+'/models/'+str(mid)
            if vid:url+='?modelVersionId='+str(vid)
        else:
            # Civitai 自己的版本路由会重定向到所属模型页，不依赖额外 API 查询。
            url=base+'/model-versions/'+str(vid)
        self.open_url(url)
        return {'ok':True,'direct':True,'msg':'已打开 '+parsed.hostname+' 的模型页面'}

    # ---------------- 对话框 ----------------
    def pick_dir(self):
        try:
            return webview.windows[0].create_file_dialog(webview.FOLDER_DIALOG)
        except Exception:
            return None

    def pick_files(self):
        try:
            r = webview.windows[0].create_file_dialog(
                webview.OPEN_DIALOG,
                file_types=("模型文件 (*.safetensors;*.ckpt;*.pt;*.pth;*.bin;*.gguf;*.onnx)", "所有文件 (*.*)"))
            return list(r) if r else []
        except Exception:
            return []

    # ---------------- 批量下载 ----------------
    def _downloadable_variants(self, version):
        """按类型过滤出的可下载变体；整版都被判成附件时返回空表。

        「被点名的文件」可以绕过类型过滤（Civitai 会把真权重标成 type=Other），这时按类型过滤必然判空，
        不能让它把入队链路炸回「该版本没有可下载的权重」——命名与变体后缀只关心「有没有并列变体」。
        """
        try:
            return self.api.model_files(version)
        except civitai_api.CivitaiError:
            return []

    def _variant_suffix(self, version, file):
        files = self._downloadable_variants(version)
        def cleaned(f):
            return model_manager.clean_model_name(model_manager.sanitize_filename(os.path.splitext(f.get("name") or "")[0]), self.cfg.get("rename_clean_rules"))
        if sum(cleaned(f).lower() == cleaned(file).lower() for f in files) > 1:
            index = next((i for i, f in enumerate(files) if f is file or f.get("id") == file.get("id")), 0)
            return "-file-" + str(file.get("id") if file.get("id") is not None else index + 1)
        return ""

    def _choose_model_files(self, version):
        if not hasattr(self, "_file_choices"): self._file_choices = FileChoiceBroker()
        return self._file_choices.choose(self.api.model_files(version), version.get("name") or "模型版本",
                                         self.cfg.get("multi_file_download", "ask"))

    def get_download_file_choice(self):
        broker = getattr(self, "_file_choices", None)
        return broker.get() if broker else None

    def get_download_file_choice_revision(self):
        broker = getattr(self, "_file_choices", None)
        return broker.revision() if broker else 0

    def get_download_file_choice_transitions(self, since=0):
        broker = getattr(self, "_file_choices", None)
        return broker.transitions(since) if broker else []

    def respond_download_file_choice(self, identity, indices=None, pause=False):
        broker = getattr(self, "_file_choices", None)
        return broker.respond(identity, indices, pause) if broker else {"ok": False, "msg": "没有待选择的下载"}

    def acknowledge_download_file_choice(self, identity):
        broker = getattr(self, '_file_choices', None)
        return broker.acknowledge(identity) if broker else {'ok': False, 'msg': '没有待选择的下载'}

    @requires_civitai_key("dict")
    def parse_urls(self, urls):
        """解析 URL 并加入下载队列（后台线程），返回任务 id 用于轮询进度"""
        urls = [u for u in (urls or []) if u and u.strip()]
        if not urls:
            return {"started": False, "msg": "没有链接"}
        _target, target_err = self._download_target_state()
        if target_err:
            return {"started": False,
                    "msg": target_err + "；请重新选择或清空下载目标文件夹后再试"}
        batch = {"batch_id": uuid.uuid4().hex, "batch_started_at": time.time()}
        state = {"running": True, "total": len(urls), "done": 0, "items": [], "finished": False}
        self._parse_state = state

        def work():
            api = self.api
            for u in urls:
                try:
                    model_id, version_id = api.resolve_url(u)
                    if not version_id:
                        m = api.get_model(model_id)
                        vs = m.get("modelVersions") or []
                        if not vs:
                            state["items"].append({"url": u, "ok": False, "msg": "模型没有可用版本"})
                            state["done"] += 1
                            continue
                        version_id = vs[0]["id"]
                    version = api.get_model_version(version_id)
                    # 付费/未解锁 → 不入队，标记 paid 供前端选择「仍要下载」
                    model_obj = None
                    try:
                        if not model_id and version.get("modelId"):
                            model_id = str(version.get("modelId"))
                        if model_id:
                            model_obj = api.get_model(model_id)
                    except civitai_api.CivitaiError:
                        pass
                    paid = self._paid_access_info(version, model_obj)
                    if paid:
                        state["items"].append({"url": u, "ok": False, **paid})
                        state["done"] += 1
                        continue
                    is_workflow = (related_models.is_workflow_model(model_obj)
                                   and self.cfg.get("workflow_download_enabled", True))
                    files = api.workflow_files(version) if is_workflow else self._choose_model_files(version)
                    if not files:
                        state["items"].append({"url": u, "ok": False, "cancelled": True, "msg": "已取消文件下载"})
                        state["done"] += 1
                        continue
                    if len(files) > 1:
                        probe = (self._download_target_state()[0]
                                 or self._route_probe_dir(model_obj, version, files[0])
                                 or self.cfg.get("download_dir") or "")
                        blockers, warnings = self._download_batch_space_check(files, probe)
                        if blockers:
                            state["items"].append({"url": u, "ok": False,
                                                   "msg": "；".join(blockers),
                                                   "blockers": blockers, "warnings": warnings})
                            state["done"] += 1
                            continue
                    for f in files:
                        hashes = f.get("hashes") or {}
                        model_obj = None
                        model_name = ""
                        if model_id:
                            try:
                                model_obj = api.get_model(model_id)
                                model_name = model_obj.get("name") or ""
                            except civitai_api.CivitaiError:
                                pass
                        fname = model_naming.download_name(self.cfg, f, model_name, version.get("name", ""), multi=len(api.model_files(version)) > 1)
                        if self._variant_suffix(version, f) and self.cfg.get("download_name_mode", "original") == "original":
                            base, ext = os.path.splitext(fname)
                            suffix=model_manager.sanitize_filename(version.get("name", "")) if version.get("name") else ""
                            if self.cfg.get("filename_include_version") and suffix and base.endswith("-"+suffix):base=base[:-(len(suffix)+1)]
                            fname=model_naming.append_version(base+self._variant_suffix(version,f),suffix,self.cfg.get("filename_include_version"))+ext
                        sd_d = (self.cfg.get("site_domain", "civitai.red") or "civitai.red").strip("/")
                        site_base = sd_d if "://" in sd_d else "https://" + sd_d
                        meta = {}
                        selected_version = dict(version, files=[dict(f, primary=True)] + [dict(other, primary=False) for other in version.get("files", []) if other is not f])
                        try:
                            meta = {
                                "info": reverse_parse.build_info(model_obj, selected_version, site_base),
                                "sd": reverse_parse.build_sd_metadata(model_obj, selected_version, site_base),
                            }
                        except Exception:
                            pass
                        wf_dir = self._workflow_dest_dir() if is_workflow else ""
                        task = downloader.DownloadTask(
                            url=api.file_download_url(version, f),
                            # 工作流模型（Archive zip）统一落 <下载目录>/Workflows；其余下载开始时才解析落地目录
                            dest_dir=wf_dir,
                            filename=fname,
                            expected_sha256=hashes.get("SHA256") or "",
                            info={**batch, "fileId": f.get("id"), "modelName": model_name,
                                  "versionName": version.get("name", ""), "url": u, "meta": meta,
                                  # 底模要落到历史行：状态查询走 mid/vid 快路径时不读快照，
                                  # 只靠快照回填的话新下载的记录 base_model 永远是空串（实测过）
                                  "baseModel": version.get("baseModel") or "",
                                  # 扩展跟踪要按版本认任务：同模型重下新版时不能拿旧 done 当结果
                                  "model_id": str(model_id or ""),
                                  "version_id": str(version_id or "")})
                        # 按类型分流（与 _enqueue_one 同一判定）：这条是下载页主链路，漏了它分流就不生效
                        routed, route_reason, route_source = self._route_dest_dir(
                            model_obj, version, f, os.path.splitext(fname)[0])
                        task.info["route_reason"] = route_reason
                        task.info["route_source"] = route_source
                        if routed:
                            task.info["routed_dir"] = routed
                        tdir = (routed or wf_dir or self._download_target_state()[0]
                                or self.cfg.get("download_dir") or "").strip()
                        dup = self._download_duplicate(
                            version_id, f.get("id"), hashes.get("SHA256"), fname, tdir)
                        if dup:
                            state["items"].append({
                                "url": u, "ok": False, "skipped": True,
                                "msg": self._download_duplicate_msg(dup),
                                "dest_dir": dup.get("path") or tdir,
                                "route_reason": route_reason})
                            continue
                        size_bytes, size_known = self._preflight_file_size(f)
                        blockers, warnings = self._download_placement_check(
                            tdir, fname, size_bytes, size_known)
                        if blockers:
                            state["items"].append({
                                "url": u, "ok": False, "msg": "；".join(blockers),
                                "blockers": blockers, "warnings": warnings,
                                "dest_dir": tdir, "route_reason": route_reason})
                            continue
                        task.info["warnings"] = warnings
                        self._prefetch_task_cover(task)
                        self.dl.add_task(task)
                        ok_msg = "已加入: %s" % fname
                        if warnings:
                            ok_msg += "（注意：%s）" % "；".join(warnings[:2])
                        state["items"].append({"url": u, "ok": True, "msg": ok_msg,
                                               "dest_dir": routed or wf_dir or "", "route_reason": route_reason,
                                               "warnings": warnings})
                except Exception as e:
                    state["items"].append({"url": u, "ok": False, "msg": str(e)[:120]})
                state["done"] += 1
            state["running"] = False
            state["finished"] = True

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    def get_parse_state(self):
        return getattr(self, "_parse_state", {"running": False, "items": [], "finished": False})

    # ---------------- 通用直链下载 / 剪贴板 / 完成后动作 / 页面抓取 ----------------
    @staticmethod
    def _valid_direct_url(url):
        try:
            parts = urllib.parse.urlsplit(str(url or "").strip())
        except Exception:
            return False
        return (parts.scheme in ("http", "https") and bool(parts.hostname)
                and not parts.username and not parts.password)

    def add_direct_downloads(self, urls, options=None):
        """把任意 HTTP(S) 直链加入下载队列（不要求 Civitai API Key）。"""
        import concurrent.futures
        if isinstance(urls, str):
            urls = [line.strip() for line in urls.splitlines() if line.strip()]
        if not isinstance(urls, (list, tuple)):
            urls = []
        cleaned = []
        for item in urls:
            value = str(item or "").strip()
            if value and value not in cleaned:
                cleaned.append(value)
        if not cleaned:
            return {"ok": False, "started": False, "msg": "没有链接", "items": [], "added": 0, "failed": 0}
        if len(cleaned) > 100:
            return {"ok": False, "started": False, "msg": "单次最多添加 100 条直链",
                    "items": [], "added": 0, "failed": 0}
        if isinstance(options, str):
            try:
                options = json.loads(options or "{}")
            except (TypeError, ValueError):
                options = {}
        opts = options if isinstance(options, dict) else {}
        explicit_dest = str(opts.get("dest_dir") or "").strip()
        if explicit_dest:
            explicit_dest = os.path.abspath(explicit_dest)
            try:
                os.makedirs(explicit_dest, exist_ok=True)
            except OSError as exc:
                return {"ok": False, "started": False, "items": [], "added": 0, "failed": 0,
                        "msg": "无法创建保存目录：%s" % str(exc)[:120]}
            if not os.path.isdir(explicit_dest) or not os.access(explicit_dest, os.W_OK):
                return {"ok": False, "started": False, "items": [], "added": 0, "failed": 0,
                        "msg": "保存目录不可写：%s" % explicit_dest}
        target, target_err = self._download_target_state()
        if target_err and not explicit_dest:
            return {"ok": False, "started": False, "items": [], "added": 0, "failed": 0,
                    "msg": target_err + "；请重新选择或清空下载目标文件夹后再试"}
        base_dir = explicit_dest or target or str(self.cfg.get("download_dir") or "").strip()
        if not base_dir:
            return {"ok": False, "started": False, "items": [], "added": 0, "failed": 0,
                    "msg": "没有可用的下载目录，请先在设置里选择下载目录"}
        referer = str(opts.get("referer") or "").strip()[:2000]
        cookie = str(opts.get("cookie") or "").strip()[:8000]
        user_agent = str(opts.get("user_agent") or "").strip()[:500]
        try:
            speed_limit_kb = max(0, min(1048576, int(float(opts.get("speed_limit_kb") or 0))))
        except (TypeError, ValueError, OverflowError):
            speed_limit_kb = 0
        single_filename = ""
        if len(cleaned) == 1 and str(opts.get("filename") or "").strip():
            single_filename = downloader.sanitize_direct_filename(str(opts.get("filename")).strip())
        probe_headers = {}
        if referer:
            probe_headers["Referer"] = referer
        if cookie:
            probe_headers["Cookie"] = cookie
        if user_agent:
            probe_headers["User-Agent"] = user_agent

        def probe_one(value):
            return downloader.probe_direct_url(value, self.cfg, probe_headers, timeout=15)

        with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(cleaned))) as pool:
            probes = list(pool.map(probe_one, cleaned))
        batch = {"batch_id": uuid.uuid4().hex, "batch_started_at": time.time()}
        categories_enabled = self.cfg.get("direct_download_categories", True) is not False
        active_urls = set()
        try:
            for task in list(self.dl.tasks):
                if getattr(task, "status", "") in (downloader.ST_PENDING, downloader.ST_DOWNLOADING,
                                                   downloader.ST_RETRYING, downloader.ST_PAUSED):
                    active_urls.add(str((task.info or {}).get("url") or task.url or ""))
        except Exception:
            pass
        items, added, failed = [], 0, 0
        for value, probe in zip(cleaned, probes):
            if not self._valid_direct_url(value):
                failed += 1
                items.append({"url": value, "ok": False, "msg": "仅支持 http/https 链接（不支持账号密码内嵌）"})
                continue
            if value in active_urls:
                failed += 1
                items.append({"url": value, "ok": False, "skipped": True, "msg": "已在下载队列中"})
                continue
            filename = single_filename or probe.get("filename") or downloader.sanitize_direct_filename(
                downloader.filename_from_url(value) or "download.bin")
            category = downloader.direct_category_for(filename)
            dest = explicit_dest or (os.path.join(base_dir, category) if categories_enabled else base_dir)
            blockers, warnings = self._download_placement_check(
                dest, filename, probe.get("size") or 0, bool(probe.get("size")), for_direct=True)
            if blockers:
                failed += 1
                items.append({"url": value, "ok": False, "msg": "；".join(blockers),
                              "dest_dir": dest, "category": category})
                continue
            info = {**batch, "source": "direct", "direct": True, "url": value,
                    "final_url": probe.get("final_url") or value,
                    "site": urllib.parse.urlsplit(value).hostname or "",
                    "category": category, "dest_explicit": True, "warnings": warnings}
            if referer:
                info["referer"] = referer
            if cookie:
                info["cookie"] = cookie
            if user_agent:
                info["user_agent"] = user_agent
            if speed_limit_kb:
                info["speed_limit_kb"] = speed_limit_kb
            if probe.get("error"):
                info["probe_error"] = probe["error"]
            task = downloader.DownloadTask(url=value, dest_dir=dest, filename=filename,
                                           expected_sha256="", info=info)
            if probe.get("size"):
                task.total = int(probe["size"])
            try:
                self.dl.add_task(task)
            except Exception as exc:
                failed += 1
                items.append({"url": value, "ok": False, "msg": "入队失败：%s" % str(exc)[:120]})
                continue
            added += 1
            msg = "已加入: %s" % filename
            if warnings:
                msg += "（注意：%s）" % "；".join(warnings[:2])
            if probe.get("error"):
                msg += "（探测提示：%s）" % probe["error"]
            items.append({"url": value, "ok": True, "task_id": task.id, "filename": filename,
                          "dest_dir": dest, "category": category, "size": task.total,
                          "warnings": warnings, "msg": msg})
        return {"ok": added > 0, "started": added > 0, "added": added, "failed": failed,
                "items": items, "msg": ("已加入 %d 条直链" % added) if added else "没有加入任何直链"}

    def dl_submit_direct_from_bridge(self, url, referrer="", filename=""):
        """浏览器扩展接管下载 / 右键直链下载的桥入口。"""
        opts = {}
        if str(referrer or "").strip():
            opts["referer"] = str(referrer).strip()[:2000]
        if str(filename or "").strip():
            opts["filename"] = str(filename).strip()[:300]
        result = self.add_direct_downloads([url], opts)
        item = (result.get("items") or [{}])[0]
        if result.get("added"):
            self._notify_ext_download_started()
        return {"ok": bool(result.get("added")), "started": bool(result.get("added")),
                "msg": item.get("msg") or result.get("msg") or "",
                "task_id": item.get("task_id", ""), "filename": item.get("filename", ""),
                "dest_dir": item.get("dest_dir", "")}

    def set_task_speed_limit(self, task_id, kb=0):
        try:
            kb = max(0, min(1048576, int(float(kb or 0))))
        except (TypeError, ValueError, OverflowError):
            kb = 0
        task = next((t for t in list(self.dl.tasks) if t.id == str(task_id or "")), None)
        if task is None:
            return {"ok": False, "msg": "任务不存在"}
        if kb > 0:
            task.info["speed_limit_kb"] = kb
        else:
            task.info.pop("speed_limit_kb", None)
        task._rate_limiter = None
        task._rate_kbps = 0
        try:
            self.dl.save_tasks()
        except Exception:
            pass
        return {"ok": True, "task_id": task.id, "speed_limit_kb": kb,
                "msg": ("已设置单任务限速 %d KB/s" % kb) if kb else "已取消单任务限速"}

    def _power_state(self):
        if not hasattr(self, "_power"):
            self._power = {"action": "none", "armed_at": 0.0, "saw_active": False,
                           "countdown_until": 0.0, "fired": False, "message": ""}
        return self._power

    def _power_has_blocking(self):
        try:
            tasks = list(getattr(self.dl, "tasks", []) or [])
        except Exception:
            tasks = []
        return any(getattr(t, "status", "") in (downloader.ST_PENDING, downloader.ST_DOWNLOADING,
                                                 downloader.ST_RETRYING, downloader.ST_PAUSED)
                   for t in tasks)

    def _ensure_power_monitor(self):
        thread = getattr(self, "_power_thread", None)
        if thread is not None and thread.is_alive():
            return
        self._power_thread = threading.Thread(target=self._power_monitor_loop, daemon=True)
        self._power_thread.start()

    def _run_power_command(self, action):
        import subprocess
        if sys.platform == "win32":
            if action == "shutdown":
                cmd = ["shutdown", "/s", "/t", "0"]
            elif action == "hibernate":
                cmd = ["shutdown", "/h"]
            else:
                cmd = ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"]
        elif sys.platform == "darwin":
            if action == "shutdown":
                cmd = ["osascript", "-e", 'tell app "System Events" to shut down']
            else:
                cmd = ["pmset", "sleepnow"]
        else:
            cmd = ["systemctl", "poweroff" if action == "shutdown"
                   else ("hibernate" if action == "hibernate" else "suspend")]
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _power_monitor_loop(self):
        while True:
            state = self._power_state()
            action = state.get("action") or "none"
            if action == "none" or state.get("fired"):
                return
            if self._power_has_blocking():
                state["saw_active"] = True
            elif state.get("saw_active"):
                until = float(state.get("countdown_until") or 0)
                if until <= 0:
                    state["countdown_until"] = time.time() + POWER_COUNTDOWN_S
                elif time.time() >= until:
                    state["fired"] = True
                    state["countdown_until"] = 0.0
                    try:
                        self._run_power_command(action)
                        state["message"] = "已执行：%s" % action
                    except Exception as exc:
                        state["message"] = "执行失败：%s" % str(exc)[:120]
                    return
            time.sleep(0.5)

    def set_power_action(self, action="none"):
        action = str(action or "none").strip().lower()
        if action not in ("none", "shutdown", "sleep", "hibernate"):
            return {"ok": False, "msg": "不支持的完成后动作"}
        state = self._power_state()
        state.update({"action": action, "armed_at": time.time(), "saw_active": False,
                      "countdown_until": 0.0, "fired": False, "message": ""})
        if action != "none":
            state["saw_active"] = self._power_has_blocking()
            self._ensure_power_monitor()
        return {"ok": True, "action": action,
                "msg": "队列结束后将执行：%s" % action if action != "none" else "已关闭完成后动作"}

    def cancel_power_action(self):
        state = self._power_state()
        state.update({"action": "none", "countdown_until": 0.0, "saw_active": False,
                      "fired": False, "message": ""})
        return {"ok": True, "action": "none", "msg": "已取消完成后动作"}

    def get_power_state(self):
        state = self._power_state()
        remaining = 0
        if state.get("countdown_until"):
            remaining = max(0, int(math.ceil(float(state["countdown_until"]) - time.time())))
        return {"ok": True, "action": state.get("action") or "none",
                "countdown_s": remaining, "fired": bool(state.get("fired")),
                "message": state.get("message") or ""}

    @staticmethod
    def _extract_http_urls(text):
        found = []
        for match in re.finditer(r"https?://[^\s<>\"'`]+", str(text or ""), re.I):
            url = match.group(0).rstrip(".,;:!?)]}>\"'")
            if url and url not in found:
                found.append(url)
        return found

    def _clipboard_state(self):
        if not hasattr(self, "_clipboard_watch"):
            self._clipboard_watch = {"last_text": None, "seen": set()}
        return self._clipboard_watch

    def get_clipboard_candidate(self):
        state = self._clipboard_state()
        if self.cfg.get("clipboard_monitor_enabled") is not True:
            state["last_text"] = None
            return {"ok": True, "enabled": False, "urls": []}
        try:
            text = self.get_clipboard() or ""
        except Exception:
            text = ""
        if state["last_text"] is None:
            state["last_text"] = text
            return {"ok": True, "enabled": True, "urls": []}
        if text == state["last_text"]:
            return {"ok": True, "enabled": True, "urls": []}
        state["last_text"] = text
        fresh = []
        for url in self._extract_http_urls(text):
            if url in state["seen"]:
                continue
            state["seen"].add(url)
            fresh.append(url)
        if len(state["seen"]) > 500:
            state["seen"] = set(list(state["seen"])[-300:])
        return {"ok": True, "enabled": True, "urls": fresh[:10], "count": len(fresh)}

    def dismiss_clipboard_urls(self, urls=None):
        state = self._clipboard_state()
        for url in (urls or []):
            if isinstance(url, str) and url.strip():
                state["seen"].add(url.strip())
        return {"ok": True}

    def grab_page_links(self, url, filter=""):
        """抓取页面里的可下载链接（<a>/<video>/<audio>/<source>），按类型筛选。"""
        import urllib.request
        from html.parser import HTMLParser
        url = str(url or "").strip()
        if not self._valid_direct_url(url):
            return {"ok": False, "msg": "请输入有效的 http/https 页面地址", "links": []}
        proxy = self.cfg.get("proxy_address") if self.cfg.get("proxy_enabled") else None
        opener = civitai_api.build_opener(proxy, self.cfg.get("ssl_verify", True))
        req = urllib.request.Request(url, headers={
            "User-Agent": downloader.DIRECT_UA,
            "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
        })
        try:
            with opener.open(req, timeout=20) as resp:
                final_url = resp.geturl() or url
                content_type = str(resp.headers.get("Content-Type") or "")
                raw = resp.read(2 * 1024 * 1024 + 1)
        except Exception as exc:
            return {"ok": False, "msg": "抓取失败：%s" % str(exc)[:160], "links": []}
        if len(raw) > 2 * 1024 * 1024:
            raw = raw[:2 * 1024 * 1024]
        charset = "utf-8"
        match = re.search(r"charset=([\w-]+)", content_type, re.I)
        if match:
            charset = match.group(1)
        try:
            text = raw.decode(charset, "replace")
        except Exception:
            text = raw.decode("utf-8", "replace")

        class _LinkParser(HTMLParser):
            def __init__(self):
                super().__init__(convert_charrefs=True)
                self.links = []
                self.title = ""
                self._in_title = False
                self._href = None
                self._text = []

            def handle_starttag(self, tag, attrs):
                tag = tag.lower()
                if tag == "title":
                    self._in_title = True
                if tag == "a":
                    href = dict(attrs).get("href")
                    if href:
                        self._href = href
                        self._text = []
                elif tag in ("video", "audio", "source"):
                    src = dict(attrs).get("src")
                    if src:
                        self.links.append((src, ""))

            def handle_data(self, data):
                if self._in_title:
                    self.title += data
                if self._href is not None:
                    self._text.append(data)

            def handle_endtag(self, tag):
                tag = tag.lower()
                if tag == "title":
                    self._in_title = False
                if tag == "a" and self._href is not None:
                    self.links.append((self._href, " ".join("".join(self._text).split())))
                    self._href = None
                    self._text = []

        parser = _LinkParser()
        try:
            parser.feed(text)
        except Exception:
            pass
        wanted = str(filter or "").strip().lower()
        links, seen = [], set()
        for href, label in parser.links:
            href = str(href or "").strip()
            if not href or href.startswith(("#", "javascript:", "mailto:", "data:", "blob:")):
                continue
            absolute = urllib.parse.urljoin(final_url, href)
            try:
                parts = urllib.parse.urlsplit(absolute)
            except Exception:
                continue
            if parts.scheme not in ("http", "https") or not parts.hostname:
                continue
            absolute = urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))
            if absolute in seen:
                continue
            seen.add(absolute)
            name = downloader.filename_from_url(absolute) or ""
            category = downloader.direct_category_for(name) if name else "Other"
            if wanted and wanted != "all" and category.lower() != wanted:
                continue
            links.append({"url": absolute, "text": label[:200], "filename": name, "category": category})
            if len(links) >= 500:
                break
        return {"ok": True, "page_url": url, "final_url": final_url,
                "title": " ".join(parser.title.split())[:200], "links": links, "total": len(links)}

    # ---------------- 下载管理 ----------------
    def _asset_state_path(self):
        return os.path.join(config.APP_DIR, "asset_state.json")

    def _asset_media_ledger(self):
        try:
            path = os.path.join(config.APP_DIR, "tab_cleanup.json")
            return tab_cleanup.load(path).get("ledger") or {}
        except Exception:
            return {}

    def _asset_inputs(self):
        tasks = []
        for task in getattr(getattr(self, "dl", None), "tasks", []) or []:
            try:
                tasks.append(task.to_dict())
            except Exception:
                continue
        try:
            history = list(self.dl.get_history()) if getattr(self, "dl", None) is not None else []
        except Exception:
            history = []
        return tasks, history, list(getattr(self, "model_rows", None) or []), self._asset_media_ledger()

    def asset_reconcile(self, preview=False):
        """把任务/历史/模型行/媒体账本归并成资产真相；preview=True 不写盘。"""
        tasks, history, models, ledger = self._asset_inputs()
        return asset_state.reconcile(self._asset_state_path(), tasks=tasks, history=history,
                                     models=models, media_ledger=ledger, preview=preview is True)

    def _asset_report(self, limit=20, persist=False):
        latest = self.asset_reconcile(preview=not persist)
        report = asset_state.audit(latest.get("records") or {}, limit=limit)
        report.update({
            "records_total": latest.get("total", 0),
            "persisted": bool(persist),
            "added": latest.get("added", 0),
            "updated": latest.get("updated", 0),
        })
        return report

    def asset_audit(self, limit=20):
        """库级资产体检：只读汇总，不写资产账本，也不移动/删除文件。"""
        return self._asset_report(limit=limit, persist=False)

    def asset_sync(self, limit=20):
        """把当前任务/历史/模型行/媒体账本归并结果写入派生资产账本。

        只更新 ledger，不删除、不移动、不重命名任何用户文件；修复动作仍留给后续显式流程。
        """
        return self._asset_report(limit=limit, persist=True)

    def asset_states(self, kind="", query="", status="", limit=50):
        path = self._asset_state_path()
        if not os.path.isfile(path):
            self.asset_reconcile(preview=False)
        return asset_state.find(path, kind=kind, query=query, status=status, limit=limit)

    def asset_status_map(self):
        path = self._asset_state_path()
        if not os.path.isfile(path):
            self.asset_reconcile(preview=False)
        return asset_state.status_map(path)

    def _asset_sync_tasks(self, rows):
        """任务终态出现后低频落账；放后台线程，别把 AI/UI 的任务查询拖到秒级。

        旧实现直接在 get_tasks 的请求线程里读改写 asset_state.json，审计里首次
        GET /api/automation/tasks 因此要 0.9s。落账失败只影响资产体检，下一次窗口重试。
        """
        if time.time() - float(getattr(self, "_asset_sync_at", 0) or 0) < 10:
            return
        if getattr(self, "_asset_sync_running", False):
            return
        terminal = [row for row in rows or [] if row.get("status") in ("done", "error", "canceled")]
        if not terminal:
            return
        self._asset_sync_at = time.time()
        # 首次落账同步做一次：测试与退出路径需要确定的完成点；之后都放后台，避免
        # 每 10 秒把一次磁盘检查塞进任务查询。
        if not getattr(self, "_asset_sync_warmed", False):
            self._asset_sync_warmed = True
            try:
                asset_state.reconcile(self._asset_state_path(), tasks=terminal)
            except Exception:
                pass
            return
        self._asset_sync_running = True

        def _work():
            try:
                asset_state.reconcile(self._asset_state_path(), tasks=terminal)
            except Exception:
                pass
            finally:
                self._asset_sync_running = False

        threading.Thread(target=_work, daemon=True, name="cft-asset-sync").start()

    def _task_row(self, t):
        """单个任务的展示行（get_tasks / 增量同步共用，避免两套字段漂移）。"""
        import download_binding
        import download_diagnosis
        remaining = max(0, int(t.total or 0) - int(t.downloaded or 0))
        speed = max(0.0, float(t.speed or 0))
        eta_s = int(math.ceil(remaining / speed)) if t.status == "downloading" and speed > 0 and remaining > 0 else None
        err_meta = download_diagnosis.task_meta(t.status, t.error, t.verification_status)
        return {
            "id": t.id, "task_id": t.id,
            "job_id": str((t.info or {}).get("job_id") or ""),
            "filename": t.filename, "status": t.status,
            "progress": t.progress, "speed": t.speed, "eta_s": eta_s,
            "downloaded": t.downloaded, "total": t.total,
            "error": t.error, "dest_dir": t.dest_dir,
            # 分流任务的 dest_dir 在「下载开始那一刻」才写入，列表要先看到落点与原因
            "routed_dir": (t.info or {}).get("routed_dir", ""),
            "route_reason": (t.info or {}).get("route_reason", ""),
            "hash_mismatch": t.status == downloader.ST_ERROR and "SHA256 校验失败" in t.error,
            "error_category": err_meta["error_category"],
            "error_label": err_meta["error_label"],
            "retryable": err_meta["retryable"],
            # 完整性校验结果要能直接被 AI 读到：只有 hash_mismatch 分不清「校验通过」与「没校验」
            "expected_sha256": t.expected_sha256,
            "actual_sha256": t.actual_sha256,
            "verification_status": t.verification_status,
            "manual_binding": download_binding.binding_matches(t),
            "url": (t.info or {}).get("url", ""),
            "source": str((t.info or {}).get("source") or ("civitai" if ((t.info or {}).get("model_id") or (t.info or {}).get("version_id")) else "")),
            "speed_limit_kb": int((t.info or {}).get("speed_limit_kb") or 0),
            "category": str((t.info or {}).get("category") or ""),
            "site": str((t.info or {}).get("site") or ""),
            "model_id": str((t.info or {}).get("model_id") or ""),
            "version_id": str((t.info or {}).get("version_id") or ""),
            "modelName": (t.info or {}).get("modelName", ""),
            "versionName": (t.info or {}).get("versionName", ""),
            # 收尾（元数据/封面/视频/旧版清理）失败留痕：列表要能提示「下完了但库不完整」
            "postprocess_errors": list((t.info or {}).get("postprocess_errors") or []),
            "postprocess": (t.info or {}).get("postprocess"),
            "postprocess_repair": (t.info or {}).get("postprocess_repair"),
            # 落点在模型管理/ComfyUI 之外：下载成功但新模型可能看不见（只提示，不自动搬）
            "visibility_warning": (t.info or {}).get("visibility_warning", ""),
            "created_at": t.created_at, "finished_at": t.finished_at,
            "batch_id": getattr(t, "batch_id", ""), "batch_started_at": getattr(t, "batch_started_at", None),
        }

    def download_evidence(self, task_id, limit=100):
        """只读：某条下载的作业账本与状态时间线。"""
        try:
            limit = max(1, min(500, int(limit or 100)))
        except (TypeError, ValueError, OverflowError):
            limit = 100
        dl = getattr(self, "dl", None)
        if dl is None:
            return {"ok": False, "code": "unavailable", "task_id": str(task_id or ""),
                    "msg": "下载器未就绪"}
        return dl.job_evidence(task_id, limit)

    def get_tasks(self):
        """精简任务列表（不含 meta/info 大对象）"""
        with self.dl._lock:
            out = [self._task_row(t) for t in self.dl.tasks]
        self._asset_sync_tasks(out)
        return out

    def get_task_updates(self, since=0):
        """下载页轮询用的差量：只返回 revision 之后变化的任务与已删除 id。

        全表由 get_tasks 提供；这里不改变旧接口，旧桌面端/扩展仍可继续用 get_tasks。
        since<=0 或客户端 revision 超前时 reset=True，updated 为全表。
        """
        try:
            since = int(since or 0)
        except (TypeError, ValueError, OverflowError):
            since = 0
        snapshot = self.dl.task_updates_since(since)
        updated = [self._task_row(t) for t in (snapshot.get("updated") or [])]
        removed = [str(item) for item in (snapshot.get("removed") or [])]
        if updated:
            self._asset_sync_tasks(updated)
        return {"ok": True,
                "revision": int(snapshot.get("revision") or 0),
                "reset": bool(snapshot.get("reset")),
                "updated": updated,
                "removed": removed,
                "total": int(snapshot.get("total") or 0)}

    def download_task_action(self, task_id, action="cancel", confirm=False):
        """扩展/桌面的统一任务动作：cancel、retry、pause、resume。

        只按稳定 task_id 操作；终态任务不取消，取消会移除队列行但保留历史。
        """
        action = str(action or "").strip().lower()
        if action not in ("cancel", "retry", "pause", "resume"):
            return {"ok": False, "msg": "不支持的任务动作：%s" % action[:20]}
        task = next((t for t in list(self.dl.tasks) if t.id == str(task_id or "")), None)
        if task is None:
            return {"ok": False, "msg": "任务不存在或已从队列移除"}
        terminal = task.status in (downloader.ST_DONE, downloader.ST_ERROR,
                                   downloader.ST_CANCELED)
        if action == "cancel":
            if terminal:
                return {"ok": False, "msg": "任务已结束，不能取消"}
            result = self.dl.remove_task(task)
            return {"ok": bool(result.get("ok")), "action": action,
                    "msg": result.get("msg") or "已取消", "task_id": task.id}
        if action == "retry":
            if task.status not in (downloader.ST_ERROR, downloader.ST_CANCELED):
                return {"ok": False, "msg": "只有失败或已取消的任务可以重试"}
            self.dl.retry_task(task)
            return {"ok": True, "action": action, "task_id": task.id,
                    "msg": "已重新入队"}
        if action == "pause":
            if task.status not in (downloader.ST_PENDING, downloader.ST_DOWNLOADING,
                                   downloader.ST_RETRYING):
                return {"ok": False, "msg": "当前状态不能暂停"}
            self.dl.pause_task(task)
            return {"ok": True, "action": action, "task_id": task.id, "msg": "已暂停"}
        if task.status != downloader.ST_PAUSED:
            return {"ok": False, "msg": "只有已暂停的任务可以继续"}
        self.dl.resume_task(task)
        return {"ok": True, "action": action, "task_id": task.id, "msg": "已继续"}

    def inspect_download_binding(self, task_id):
        import download_binding
        task = next((t for t in list(self.dl.tasks) if t.id == task_id), None)
        if not task or task.id in self.dl._active_ids:
            return {"ok": False, "msg": "任务不存在或仍在下载，不能关联"}
        try: return download_binding.inspect(task)
        except (OSError, ValueError, TypeError) as e: return {"ok": False, "msg": str(e)}

    def bind_download_metadata(self, task_id, actual_sha256, confirmed=False):
        """Only explicit association: not a successful-download callback, never delete old models."""
        import download_binding
        try:
            with self.dl._lock:
                task = next((t for t in self.dl.tasks if t.id == task_id), None)
                if not task or task.id in self.dl._active_ids:
                    return {"ok": False, "msg": "任务不存在或仍在下载，不能关联"}
                result = download_binding.associate(task, actual_sha256, confirmed, self.cfg)
            saved = self.dl.save_tasks()
            result['record_saved'] = saved
            if not saved: result['msg'] += '；下载记录保存失败，关联信息文件已写入'
            # Reuse already downloaded history thumbnail. Never overwrite a custom cover.
            source = self._history_asset(task.id, '.jpg')
            cover = os.path.splitext(result['path'])[0] + '.preview.jpg'
            if self.cfg.get('download_cover', True) and os.path.isfile(source) and not model_manager.find_cover(result['path']):
                try:
                    with open(source, 'rb') as inp, open(cover, 'xb') as out: shutil.copyfileobj(inp, out)
                except OSError: pass
            threading.Thread(target=self._cache_history_task, args=(task,), daemon=True).start()
            return result
        except (OSError, ValueError, TypeError) as e:
            return {"ok": False, "msg": str(e)}

    def _ensure_download_preview(self, path, info, task_id='', allow_network=True):
        """复用历史/详情缓存落一张真实预览；不覆盖用户已有封面，也不跟随链接写盘。"""
        import io,base64
        from PIL import Image,ImageOps
        if not os.path.isfile(path):return None
        model_dir=os.path.dirname(os.path.abspath(path))
        if not _fill_root_writable(model_dir):return None
        info=info if isinstance(info,dict) else {}
        existing=model_manager.find_cover(path)
        if existing and os.path.dirname(os.path.abspath(existing))==model_dir:
            try:
                if not _is_reparse_path(existing) and not os.path.islink(existing):
                    with Image.open(existing) as im:im.verify()
                    return existing
                return None
            except (OSError,ValueError):return None
        target=os.path.splitext(path)[0]+'.preview.png'
        if os.path.lexists(target):return None
        images=[i for i in (info.get('images') or [])
                if isinstance(i,dict) and i.get('url') and not _is_video_entry(i)]
        candidates=[]
        if existing:candidates.append(existing)
        if task_id:candidates.append(self._history_asset(task_id,'.jpg'))
        for item in images:
            for size in (1024,512,256,160):candidates.append(self._detail_cache_path(item['url'],size))
        def persist(data):
            # Exclusive create protects covers added by the user while this task was running.
            if os.path.lexists(target):raise FileExistsError(target)
            if _is_reparse_path(target) or os.path.islink(target) or not _fill_root_writable(model_dir):
                raise OSError('cover target is not writable')
            with Image.open(io.BytesIO(data)) as source:
                source.draft('RGB',(2048,2048))
                im=ImageOps.exif_transpose(source).convert('RGB')
                im.thumbnail((2048,2048),Image.Resampling.LANCZOS)
                out=io.BytesIO();im.save(out,'PNG');payload=out.getvalue();im.close()
            with open(target,'xb') as f:f.write(payload)
            _cover_index_forget(path)
            _cover_memory_forget(self,path)
            return target
        for candidate in candidates:
            if not os.path.isfile(candidate):continue
            try:
                if os.path.lexists(target):return None
                with open(candidate,'rb') as f:return persist(f.read(32*1024*1024))
            except FileExistsError:return None
            except (OSError,ValueError):continue
        if allow_network:
            for item in images[:3]:
                try:
                    if os.path.lexists(target):return None
                    thumb=self.get_cover_b64(item['url'],1024,timeout=8)
                    if thumb:return persist(base64.b64decode(thumb,validate=True))
                except FileExistsError:return None
                except (OSError,ValueError,TypeError):continue
        return None

    def _prefetch_task_cover(self, task):
        """Fetch thumbnail before enqueuing model data. Never write into model folders."""
        if not self.cfg.get("download_cover", True): return
        images = ((task.info or {}).get("meta", {}).get("info") or {}).get("images") or []
        url = _pick_cover_url(images)
        if not url: return
        try:
            import base64,tempfile
            thumb = self.get_cover_b64(url, 512, timeout=3)
            if not isinstance(thumb, str) or not thumb: return
            target = self._history_asset(task.id, ".jpg");os.makedirs(os.path.dirname(target),exist_ok=True)
            fd,tmp=tempfile.mkstemp(dir=os.path.dirname(target),suffix=".tmp")
            try:
                with os.fdopen(fd,"wb") as f:f.write(base64.b64decode(thumb))
                os.replace(tmp,target)
            finally:
                if os.path.exists(tmp):os.unlink(tmp)
        except Exception: pass  # Missing covers / network timeout must not block downloading.

    def get_task_thumbnails(self, task_ids):
        import base64
        requested = set(str(i) for i in (task_ids or [])[:40])
        with self.dl._lock: tasks = [t for t in self.dl.tasks if t.id in requested]
        result = {}
        for task in tasks:
            try:
                with open(self._history_asset(task.id, ".jpg"), "rb") as f: result[task.id] = base64.b64encode(f.read()).decode()
            except OSError:
                if task.status != downloader.ST_DONE and self.cfg.get("download_cover",True):
                    with self.dl._lock:
                        attempted=getattr(self,"_thumb_attempted",None)
                        if attempted is None:self._thumb_attempted=attempted=set()
                        if task.id in attempted:continue
                        attempted.add(task.id)
                        pool=getattr(self,"_thumb_pool",None)
                        if pool is None:
                            from concurrent.futures import ThreadPoolExecutor
                            self._thumb_pool=pool=ThreadPoolExecutor(max_workers=2,thread_name_prefix="cft-cover")
                    pool.submit(self._prefetch_task_cover,task)
        return result

    def _history_asset(self, task_id, suffix):
        import hashlib
        return os.path.join(config.APP_DIR, "history_assets", hashlib.sha256(str(task_id).encode()).hexdigest() + suffix)

    def get_task_hover_cover(self, task_id):
        """Separate high-quality hover source; never enlarge the queue's small icon."""
        import base64, io, image_gallery
        from PIL import Image
        task=next((t for t in self.dl.tasks if t.id==task_id),None)
        history=next((r for r in self.dl.get_history() if r.get("id")==task_id),None)
        if task is None and history is None:return ""
        path=(os.path.join(task.dest_dir,task.filename) if task else history.get("file_path") or os.path.join(history.get("dest_dir",""),history.get("filename","")))
        info=(task.info or {}).get("meta",{}).get("info",{}) if task else {}
        if not info:
            try:
                with open(self._history_asset(task_id,".json"),encoding="utf-8") as f:info=json.load(f)
            except (OSError,ValueError):info={}
        images=info.get("images") or []
        url=_pick_cover_url(images)
        if url:
            cached=image_gallery.cache_load({"url":url},self.cfg,"original")
            if cached:
                try:
                    with Image.open(io.BytesIO(cached)) as im:
                        im=im.convert("RGB");im.thumbnail((1536,1536));buf=io.BytesIO();im.save(buf,"JPEG",quality=96,subsampling=0)
                    return base64.b64encode(buf.getvalue()).decode()
                except (OSError,ValueError):pass
            from urllib.parse import urlsplit
            if urlsplit(url).scheme=="https" and urlsplit(url).hostname=="image.civitai.com":
                high=self.get_cover_b64(url,1024,timeout=8)
                if high:return high
        cover=model_manager.find_cover(path)
        if cover and os.path.isfile(cover):
            try:
                with Image.open(cover) as im:
                    im=im.convert("RGB");im.thumbnail((1536,1536));buf=io.BytesIO();im.save(buf,"JPEG",quality=96,subsampling=0)
                return base64.b64encode(buf.getvalue()).decode()
            except (OSError,ValueError):pass
        return ""

    def _cache_history_task(self, task):
        """历史图文独立于模型文件存储；不保留临时签名下载地址。"""
        try:
            info = (task.info or {}).get("meta", {}).get("info") or {}
            path = os.path.join(task.dest_dir, task.filename)
            if not info:
                source = model_manager.find_info_file(path)
                if source:
                    with open(source, encoding="utf-8") as f: info = json.load(f)
            def clean(value):
                if isinstance(value, dict):
                    return {k: clean(v) for k,v in value.items() if k.lower() not in ("downloadurl", "apikey", "token", "authorization")}
                if isinstance(value, list): return [clean(v) for v in value]
                if isinstance(value, str) and value.startswith(("http://", "https://")):
                    from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
                    u = urlsplit(value)
                    q = [(k,v) for k,v in parse_qsl(u.query) if not any(x in k.lower() for x in ("token", "signature", "credential", "key", "auth"))]
                    return urlunsplit((u.scheme,u.netloc,u.path,urlencode(q),""))
                return value
            info = clean(info)
            with config._json_write_lock:
                snapshot = self._history_asset(task.id, ".json")
                os.makedirs(os.path.dirname(snapshot), exist_ok=True)
                if info: config._save_json_atomic(snapshot, info)
            import base64, io
            cover = model_manager.find_cover(path)
            thumb = ""
            if cover:
                from PIL import Image
                with Image.open(cover) as im:
                    im = im.convert("RGB"); im.thumbnail((512,512))
                    buf = io.BytesIO(); im.save(buf, "JPEG", quality=80)
                    thumb = base64.b64encode(buf.getvalue()).decode()
            elif info.get("images"):
                thumb = self.get_cover_b64(_pick_cover_url(info["images"]), 512)
            if thumb:
                with config._json_write_lock:
                    import tempfile
                    target = self._history_asset(task.id, ".jpg")
                    os.makedirs(os.path.dirname(target),exist_ok=True)
                    fd, temp = tempfile.mkstemp(dir=os.path.dirname(target),suffix=".tmp")
                    try:
                        with os.fdopen(fd,"wb") as f: f.write(base64.b64decode(thumb))
                        os.replace(temp,target)
                    finally:
                        if os.path.exists(temp): os.unlink(temp)
            mid = info.get("modelId") or info.get("model_id") or info.get("id")
            # 站点根跟随 site_domain：用户设了 civitai.red 镜像站，点历史里的链接不该跳到 .com
            url = self._site_url(mid) if str(mid or "").isdigit() else ""
            if not url:
                import urllib.parse
                candidate = (task.info or {}).get("url", "")
                u = urllib.parse.urlsplit(candidate)
                if u.hostname in ("civitai.com", "civitai.red") and u.path.startswith("/models/"):
                    url = urllib.parse.urlunsplit(("https", u.hostname, u.path, "", ""))
            vid = info.get("versionId") or info.get("version_id")
            if not vid and isinstance(info.get("version"), dict):
                vid = info["version"].get("id")
            with self.dl._lock:
                row = self.dl.history.get(task.id)
                if row is not None:
                    ids = {}
                    if str(mid or "").isdigit():
                        ids["model_id"] = str(mid)
                    if str(vid or "").isdigit():
                        ids["version_id"] = str(vid)
                    row.update(model_url=url, cached_info=os.path.isfile(self._history_asset(task.id, ".json")),
                               cached_thumb=os.path.isfile(self._history_asset(task.id, ".jpg")), **ids)
            self.dl.save_tasks()
        except Exception as e:
            # 历史缓存失败不会让下载失败，但会让「下载历史」缺缩略图/模型链接且无人知晓
            try:
                self.log_error("history_cache", "历史缓存失败 [%s] %s" % (
                    getattr(task, "filename", ""), str(e)[:600]))
            except Exception:
                pass

    def _run_history_migration(self):
        self._history_migration_running=True
        try:self._migrate_history_cache()
        finally:self._history_migration_running=False

    def _migrate_history_cache(self):
        """旧记录按唯一文件名，或模型/版本/大小身份恢复；绝不改动模型文件。"""
        from types import SimpleNamespace
        items = self.dl.get_history()
        with self.dl._lock:
            saved = {t.id: dict(t.info or {}) for t in self.dl.tasks}
        metadata = {}
        missing = []
        for row in items:
            info = saved.get(row["id"], {}).get("meta", {}).get("info") or {}
            if not info:
                try:
                    with open(self._history_asset(row["id"], ".json"), encoding="utf-8") as f: info = json.load(f)
                except (OSError, ValueError): pass
            metadata[row["id"]] = info
            path = row.get("file_path") or os.path.join(row.get("dest_dir", ""), row.get("filename", ""))
            if row.get("status") == downloader.ST_DONE and not os.path.isfile(path): missing.append((row,path))
        def identity(info, size):
            if not isinstance(info,dict): return None
            version_info = info.get("version") or {}
            version = info.get("versionId") or info.get("version_id") or (version_info.get("id") if isinstance(version_info,dict) else None)
            model = info.get("modelId") or info.get("model_id") or info.get("id")
            try: return (str(model),str(version),int(size)) if model and version and size else None
            except (ValueError,TypeError): return None
        filenames, identities = {}, {}
        if missing:
            for root in self._models_roots():
                for candidate in model_manager.scan_models(root):
                    path = candidate["path"]
                    filenames.setdefault(candidate["name"].lower(), set()).add(path)
                    source = model_manager.find_info_file(path)
                    if source:
                        try:
                            with open(source,encoding="utf-8") as f: info = json.load(f)
                            key = identity(info,candidate["size"])
                            if key: identities.setdefault(key,set()).add(path)
                        except (OSError,ValueError,TypeError,AttributeError): pass
            for row,old_path in missing:
                matches = filenames.get(row["filename"].lower(),set())
                # 改名后文件名不可匹配时，用完整版本身份和实际大小；多个候选时保持原记录。
                if not matches:
                    key = identity(metadata.get(row["id"],{}),row.get("total") or row.get("downloaded"))
                    matches = identities.get(key,set()) if key else set()
                if len(matches) == 1: self._relocate_model(old_path,next(iter(matches)))
        for row in self.dl.get_history():
            path = row.get("file_path") or os.path.join(row.get("dest_dir", ""),row.get("filename", ""))
            info = saved.get(row["id"]) or {"meta":{"info":metadata.get(row["id"],{})}}
            if not row.get("cached_info") or not row.get("cached_thumb") or not row.get("model_url"):
                if info.get("meta",{}).get("info") or model_manager.find_info_file(path):
                    self._cache_history_task(SimpleNamespace(id=row["id"],filename=row["filename"],dest_dir=os.path.dirname(path),info=info))

    def _filter_download_history(self, q="", status="", category=""):
        """历史行过滤的单一入口：先剔除仍在队列的活跃任务，再补错误分类与搜索条件。"""
        import download_diagnosis
        pending = {t.id for t in getattr(self.dl, "tasks", []) if t.status in (
            downloader.ST_PENDING, downloader.ST_DOWNLOADING, downloader.ST_RETRYING, downloader.ST_PAUSED)}
        active = getattr(self.dl, "_active_ids", set())
        pending.update(active if isinstance(active, set) else [])
        all_items = [row for row in self.dl.get_history() if row.get("id") not in pending]
        for row in all_items:
            verification = row.get("verification_status") or ("mismatch" if row.get("hash_mismatch") else "")
            row.update(download_diagnosis.task_meta(row.get("status"), row.get("error"), verification))
            row["hash_mismatch"] = (row.get("status") == "error"
                                    and (row.get("error_category") == "sha_mismatch" or bool(row.get("hash_mismatch"))))
        all_total = len(all_items)
        query = str(q or "").strip().lower()
        if query:
            labels = {"done": "已完成", "error": "失败", "canceled": "已取消"}
            items = [row for row in all_items if query in " ".join(
                str(part or "").lower() for part in (
                    row.get("filename"), row.get("modelName"), row.get("dest_dir"),
                    labels.get(row.get("status"), ""), row.get("status"), row.get("error"),
                    row.get("error_label"), row.get("error_category")))]
        else:
            items = all_items
        wanted_status = str(status or "").strip()
        if wanted_status:
            items = [row for row in items if row.get("status") == wanted_status]
        wanted_category = str(category or "").strip()
        if wanted_category == "retryable":
            items = [row for row in items if row.get("retryable")]
        elif wanted_category:
            items = [row for row in items if row.get("error_category") == wanted_category]
        return all_items, items, all_total

    def get_download_history(self, page=None, page_size=100, q="", limit=None, status="", enrich=True, category=""):
        all_items, items, all_total = self._filter_download_history(q, status, category)
        total = len(items)
        if limit is not None:
            try:
                limit_n = max(1, min(500, int(limit)))
            except (TypeError, ValueError, OverflowError):
                limit_n = 50
            items = items[:limit_n]
        try:
            page_num = max(1, int(page or 1))
        except (TypeError, ValueError, OverflowError):
            page_num = 1
        try:
            size = max(1, min(200, int(page_size or 100)))
        except (TypeError, ValueError, OverflowError):
            size = 100
        pages = max(1, (total + size - 1) // size)
        page_num = min(page_num, pages)
        if page is not None:
            start = (page_num - 1) * size
            items = items[start:start + size]
        if not getattr(self, "_history_migration_started", False) and not getattr(self,"_storage_migrating",False):
            self._history_migration_started = True
            self._history_migration_running = True
            threading.Thread(target=self._run_history_migration, daemon=True).start()
        if enrich:
            for row in items:
                path = row.get("file_path") or os.path.join(row.get("dest_dir", ""), row.get("filename", ""))
                row["file_path"], row["file_exists"] = path, os.path.isfile(path)
                thumb = self._history_asset(row["id"], ".jpg")
                row["cached_thumb"] = os.path.isfile(thumb)
                try: row["thumb_revision"] = os.stat(thumb).st_mtime_ns
                except OSError: row["thumb_revision"] = 0
        return {"items": items, "total": total, "all_total": all_total,
                "page": page_num, "page_size": size, "pages": pages,
                "paged": page is not None, "error": self.dl.persistence_error,
                "status": str(status or "").strip(), "category": str(category or "").strip()}

    def get_download_history_ids(self, q="", status="", category="", limit=200):
        """当前筛选条件下的历史 id（供「选择全部筛选结果」跨页使用，最多 200 条）。"""
        _all, items, all_total = self._filter_download_history(q, status, category)
        try:
            limit_n = max(1, min(500, int(limit or 200)))
        except (TypeError, ValueError, OverflowError):
            limit_n = 200
        ids = [str(row.get("id")) for row in items[:limit_n] if row.get("id")]
        return {"ok": True, "ids": ids, "total": len(items), "all_total": all_total,
                "truncated": len(items) > limit_n, "limit": limit_n}

    def dl_failure_report(self, limit=100):
        """只读下载失败诊断：归类历史错误并给出建议；不重试、不改任务、不联网。"""
        try:
            import download_diagnosis
            rows = self.dl.get_history() if getattr(self, "dl", None) is not None else []
            return download_diagnosis.analyze(rows, limit)
        except Exception as e:
            return {"ok": False, "msg": "下载失败诊断失败: %s" % str(e)[:200],
                    "failures": [], "summary": {}, "totals": {},
                    "truncated": False, "warnings": []}

    def remove_download_history(self, task_id=None, ids=None, all=False, preview=False):
        """清理下载历史记录（默认只删记录 + 缩略图/信息快照，**绝不删模型文件**）。

        与「删除模型」是两件正交的事：这里只动 download_history.json 与 history_assets。
        `all=True` 清空全部（UI 的「清空历史」）；`preview=True` 只回报将删的 id，不落盘。
        幂等：重复调用不存在的 id 只记进 missing，不报错。
        「历史」的口径与界面/GET /history 一致：仍在下载/等待中的任务不算历史，已过滤掉。
        """
        visible = [row for row in (self.get_download_history(enrich=False).get("items") or []) if row.get("id")]
        wanted = []
        if all:
            wanted = [row.get("id") for row in visible]
        else:
            if task_id:
                wanted.append(task_id)
            wanted.extend(ids or [])
        seen, ordered = set(), []
        for raw in wanted:
            key = str(raw or "").strip()
            if key and key not in seen:
                seen.add(key)
                ordered.append(key)
        if not ordered:
            if all:
                return {"ok": True, "removed": [], "missing": [], "skipped": [],
                        "tasks_removed": [], "assets_removed": 0,
                        "msg": "下载历史已经是空的"}
            return {"ok": False, "msg": "需要 task_id / ids，或 all=True 清空历史",
                    "hint": "先 GET /api/automation/history 或读界面列表拿 id"}
        if preview:
            known = {str(row.get("id")) for row in visible}
            return {"ok": True, "preview": True,
                    "ids": [i for i in ordered if i in known],
                    "unknown": [i for i in ordered if i not in known],
                    "count": len([i for i in ordered if i in known])}
        result = self.dl.drop_history(ordered)
        assets = 0
        for key in result.get("removed") or []:
            for suffix in (".json", ".jpg", ".task.json"):
                path = self._history_asset(key, suffix)
                try:
                    if os.path.isfile(path):
                        os.unlink(path)
                        assets += 1
                except OSError as e:
                    # 缓存文件删不掉不影响记录已清理，但必须留痕（否则缩略图永久占位）
                    try:
                        self.log_error("history", "历史缓存删除失败 %s: %s" % (path, e))
                    except Exception:
                        pass
        result["assets_removed"] = assets
        msg = ("已清理 %d 条历史记录（其中 %d 条同时从任务列表移除）；模型文件保留"
               % (len(result.get("removed") or []), len(result.get("tasks_removed") or [])))
        if result.get("parts_cleaned"):
            msg += "；清理了 %d 个未完成临时文件" % result["parts_cleaned"]
        if result.get("missing"):
            msg += "；%d 个 ID 不存在" % len(result["missing"])
        if result.get("skipped"):
            msg += "；%d 条仍在队列中已跳过" % len(result["skipped"])
        result["msg"] = msg
        return result

    def get_history_thumbnail(self, task_id):
        import base64
        if not any(row["id"] == task_id for row in self.dl.get_history()): return ""
        try:
            with open(self._history_asset(task_id, ".jpg"), "rb") as f: return base64.b64encode(f.read()).decode()
        except OSError: return ""

    def get_history_thumbnails(self, task_ids=None):
        """批量历史缩略图：下载历史页一次取回可见行，避免 100 个单条 RPC。

        只返回确实存在于历史记录中的 id；不存在/无缩略图/读取失败都省略，调用方按缺省占位。
        """
        import base64
        if not isinstance(task_ids, (list, tuple)):
            return {}
        wanted, seen = [], set()
        for raw in task_ids:
            key = str(raw or "").strip()
            if key and key not in seen:
                seen.add(key)
                wanted.append(key)
            if len(wanted) >= 200:
                break
        known = {str(row.get("id") or "") for row in self.dl.get_history()}
        out = {}
        for key in wanted:
            if key not in known:
                continue
            try:
                with open(self._history_asset(key, ".jpg"), "rb") as fh:
                    payload = fh.read(2 * 1024 * 1024 + 1)
                if payload and len(payload) <= 2 * 1024 * 1024:
                    out[key] = base64.b64encode(payload).decode()
            except OSError:
                continue
        return out

    def get_history_detail(self, task_id):
        row = next((r for r in self.dl.get_history() if r["id"] == task_id), None)
        if not row: return json.dumps({"ok":False})
        path = row.get("file_path") or os.path.join(row.get("dest_dir", ""), row.get("filename", ""))
        live = json.loads(self.get_model_detail(path)) if os.path.isfile(path) else None
        if live and live.get("info") and live.get("covers"): return json.dumps(live,ensure_ascii=False)
        try:
            with open(self._history_asset(task_id, ".json"), encoding="utf-8") as f: info = json.load(f)
        except (OSError, ValueError): info = {}
        info=_json_safe(info) if isinstance(info,dict) else {}
        thumb = self.get_history_thumbnail(task_id)
        if live:
            if not live.get("info"): live["info"] = info
            if not live.get("covers") and thumb: live["covers"] = [{"b64":thumb,"local":False}]
            return json.dumps(live,ensure_ascii=False)
        return json.dumps({"ok":True,"path":path,"name":row["filename"],"info":info,"cached_history":True,
                           "covers":[{"b64":thumb,"local":False}] if thumb else []},ensure_ascii=False)

    def history_retry(self, task_id):
        """Retry the exact archived file; never silently choose a different primary file."""
        row = next((r for r in self.dl.get_history() if r["id"] == task_id), None)
        if not row or row.get("status") not in (downloader.ST_ERROR, downloader.ST_CANCELED):
            return {"ok":False,"msg":"只有失败或取消的记录可以重试"}
        with self.dl._lock:
            task = next((t for t in self.dl.tasks if t.id == task_id), None)
        if task:
            if task.status not in (downloader.ST_ERROR, downloader.ST_CANCELED):
                return {"ok":False,"msg":"任务已在队列中"}
            self.dl.retry_task(task)
            return {"ok":True,"msg":"已重新加入下载队列"}
        model_id, version_id, file_id = row.get("model_id"), row.get("version_id"), row.get("file_id")
        # Older archives did not persist IDs; recover only provable identity from
        # the existing metadata snapshot and recorded hash, never the latest file.
        if not model_id or not version_id:
            try:
                with open(self._history_asset(task_id, ".json"), encoding="utf-8") as f: cached = json.load(f)
                model_id = model_id or cached.get("modelId") or cached.get("id")
                version_id = version_id or cached.get("versionId") or (cached.get("version") or {}).get("id")
            except (OSError, ValueError, AttributeError): pass
        if not model_id or not version_id:
            return {"ok":False,"msg":"旧记录缺少准确文件信息，请从原模型页面重新下载"}
        try:
            version = self.api.get_model_version(version_id)
            files = self.api.model_files(version)
            if file_id:
                file = next((f for f in files if str(f.get("id")) == str(file_id)), None)
            else:
                digest = str(row.get("expected_sha256") or "").lower()
                matches = [f for f in files if digest and str((f.get("hashes") or {}).get("SHA256") or "").lower() == digest]
                file = matches[0] if len(matches) == 1 else None
            if not file: return {"ok":False,"msg":"原文件已不可用，未改为下载其他文件"}
            return self._enqueue_one(self._site_url(model_id, version_id), row.get("dest_dir"), True,
                                     version, file, model_id, batch_id=row.get("batch_id") or "",
                                     _task_id=row.get("id"))
        except Exception as e:
            return {"ok":False,"msg":str(e)[:200]}

    def history_retry_many(self, ids=None):
        """重试一组历史失败/取消记录；只接受能准确定位原文件的项。"""
        if not isinstance(ids, (list, tuple)):
            return {"ok": False, "queued": 0, "failed": 0, "skipped": 0,
                    "msg": "ids 必须是数组"}
        wanted, seen = [], set()
        for raw in ids:
            key = str(raw or "").strip()
            if key and key not in seen:
                seen.add(key)
                wanted.append(key)
            if len(wanted) >= 200:
                break
        if not wanted:
            return {"ok": False, "queued": 0, "failed": 0, "skipped": 0,
                    "msg": "没有可重试的历史记录"}
        rows = {str(row.get("id") or ""): row for row in self.dl.get_history()}
        queued, failed, skipped = 0, 0, 0
        results = []
        for key in wanted:
            row = rows.get(key)
            if not row or row.get("status") not in (downloader.ST_ERROR, downloader.ST_CANCELED):
                skipped += 1
                results.append({"id": key, "ok": False, "skipped": True,
                                "msg": "记录不是失败或取消状态"})
                continue
            result = self.history_retry(key)
            if result.get("ok"):
                queued += 1
                results.append({"id": key, "ok": True, "msg": result.get("msg") or ""})
            else:
                failed += 1
                results.append({"id": key, "ok": False, "msg": result.get("msg") or ""})
        return {"ok": bool(queued), "queued": queued, "failed": failed,
                "skipped": skipped, "items": results}

    def history_move_to(self, task_id, dest_dir):
        row = next((r for r in self.dl.get_history() if r["id"] == task_id), None)
        if not row: return {"ok":False,"msg":"历史记录不存在"}
        if row.get("status") != downloader.ST_DONE: return {"ok":False,"msg":"仅已完成且仍存在的文件可移动"}
        path = row.get("file_path") or os.path.join(row.get("dest_dir", ""), row.get("filename", ""))
        return self.move_file_to(path, dest_dir)

    def remove_download_task(self, task_id):
        task = next((t for t in list(self.dl.tasks) if t.id == task_id), None)
        if not task: return {'ok': False, 'msg': '任务已不存在'}
        result = self.dl.remove_task(task)
        if not self.dl.save_tasks(): result['msg'] += '；下载记录保存失败'
        return result

    def archive_download_task(self, task_id):
        task = next((t for t in list(self.dl.tasks) if t.id == task_id),None)
        if not task: return {"ok":False,"msg":"任务不存在"}
        if task.status not in (downloader.ST_DONE,downloader.ST_ERROR,downloader.ST_CANCELED):
            return {"ok":False,"msg":"仅结束任务可以移入历史"}
        self.dl.remove_task(task, cleanup_partial=False)
        return {"ok":True,"msg":"已移入下载历史，模型文件保留"}

    def activate_browser_ui(self):
        """启动器绑定的原地浏览器兜底：复用本实例，不重启下载后台。"""
        handler = getattr(self, "_browser_ui_handler", None)
        if not callable(handler):
            return {"ok": False, "msg": "当前实例未注册浏览器兜底入口"}
        return handler()

    def copy_text(self, text):
        """写入系统剪贴板（Windows: Win32，64 位安全 argtypes；其他: wl-copy/xclip）"""
        if not posix_compat.IS_WINDOWS:
            return posix_compat.copy_clipboard_text(text)
        import ctypes
        try:
            u = ctypes.windll.user32
            k = ctypes.windll.kernel32
            u.OpenClipboard.argtypes = [ctypes.c_void_p]
            u.OpenClipboard.restype = ctypes.c_bool
            u.EmptyClipboard.restype = ctypes.c_bool
            u.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
            u.SetClipboardData.restype = ctypes.c_void_p
            u.CloseClipboard.restype = ctypes.c_bool
            k.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
            k.GlobalAlloc.restype = ctypes.c_void_p
            k.GlobalLock.argtypes = [ctypes.c_void_p]
            k.GlobalLock.restype = ctypes.c_void_p
            k.GlobalUnlock.argtypes = [ctypes.c_void_p]
            k.GlobalUnlock.restype = ctypes.c_bool
            text = str(text or "")
            if not u.OpenClipboard(None):
                return False
            try:
                u.EmptyClipboard()
                buf = ctypes.create_unicode_buffer(text)
                size = (len(text) + 1) * 2
                h = k.GlobalAlloc(0x42, size)  # GMEM_MOVEABLE | GMEM_ZEROINIT
                if not h:
                    return False
                p = k.GlobalLock(h)
                if not p:
                    return False
                ctypes.memmove(p, buf, size)
                k.GlobalUnlock(h)
                u.SetClipboardData(13, h)  # CF_UNICODETEXT（此后 h 归剪贴板所有，不再释放）
                return True
            finally:
                u.CloseClipboard()
        except Exception:
            return False

    def get_clipboard(self):
        """读取系统剪贴板文本（Windows: Win32；其他: wl-paste/xclip）"""
        if not posix_compat.IS_WINDOWS:
            return posix_compat.get_clipboard_text()
        import ctypes
        try:
            u = ctypes.windll.user32
            k = ctypes.windll.kernel32
            u.OpenClipboard.argtypes = [ctypes.c_void_p]
            u.OpenClipboard.restype = ctypes.c_bool
            u.IsClipboardFormatAvailable.argtypes = [ctypes.c_uint]
            u.IsClipboardFormatAvailable.restype = ctypes.c_bool
            u.GetClipboardData.argtypes = [ctypes.c_uint]
            u.GetClipboardData.restype = ctypes.c_void_p
            k.GlobalLock.argtypes = [ctypes.c_void_p]
            k.GlobalLock.restype = ctypes.c_void_p
            k.GlobalUnlock.argtypes = [ctypes.c_void_p]
            k.GlobalUnlock.restype = ctypes.c_bool
            u.CloseClipboard.restype = ctypes.c_bool
            if not u.OpenClipboard(None):
                return ""
            try:
                if not u.IsClipboardFormatAvailable(13):  # CF_UNICODETEXT
                    return ""
                h = u.GetClipboardData(13)
                if not h:
                    return ""
                p = k.GlobalLock(h)
                if not p:
                    return ""
                try:
                    buf = ctypes.c_wchar_p(p)
                    return buf.value or ""
                finally:
                    k.GlobalUnlock(h)
            finally:
                u.CloseClipboard()
        except Exception:
            return ""

    def open_in_folder(self, path):
        """在资源管理器中打开并选中文件/文件夹。
        用 Windows Shell API（SHOpenFolderAndSelectItems）——这是资源管理器
        「在文件夹中显示」的底层实现：无命令行解析、不闪黑窗、路径带空格也可靠。
        之前 explorer /select 命令行方式会被桌面进程接管导致乱开桌面/我的文档。"""
        import os
        if not path or not os.path.exists(path):
            return {"ok": False, "msg": "路径不存在"}
        if not posix_compat.IS_WINDOWS:
            return posix_compat.open_in_folder(path)
        try:
            import ctypes
            from ctypes import wintypes
            path = os.path.abspath(path)
            target = path if os.path.isfile(path) else None
            folder = os.path.dirname(path) if target else path
            ctypes.windll.ole32.CoInitialize(None)
            try:
                folder_pidl = ctypes.c_void_p()
                hr = ctypes.windll.shell32.SHParseDisplayName(
                    wintypes.LPCWSTR(folder), None, ctypes.byref(folder_pidl), 0, None)
                if hr != 0 or not folder_pidl.value:
                    return {"ok": False, "msg": "无法解析目录"}
                try:
                    if target:
                        file_pidl = ctypes.c_void_p()
                        hr2 = ctypes.windll.shell32.SHParseDisplayName(
                            wintypes.LPCWSTR(target), None, ctypes.byref(file_pidl), 0, None)
                        if hr2 == 0 and file_pidl.value:
                            pidls = (ctypes.c_void_p * 1)(file_pidl)
                            ctypes.windll.shell32.SHOpenFolderAndSelectItems(
                                folder_pidl, 1, pidls, 0)
                            ctypes.windll.ole32.CoTaskMemFree(file_pidl)
                        else:
                            ctypes.windll.shell32.SHOpenFolderAndSelectItems(
                                folder_pidl, 0, None, 0)
                    else:
                        ctypes.windll.shell32.SHOpenFolderAndSelectItems(
                            folder_pidl, 0, None, 0)
                finally:
                    ctypes.windll.ole32.CoTaskMemFree(folder_pidl)
                return {"ok": True}
            finally:
                ctypes.windll.ole32.CoUninitialize()
        except Exception:
            # 兜底：ShellExecute 打开所在目录
            try:
                import os as _os
                _os.startfile(folder if not target else _os.path.dirname(path))
                return {"ok": True}
            except Exception:
                return {"ok": False, "msg": "无法打开"}

    def reveal_registered_path(self, path):
        """扩展「打开所在目录」：只接受本机已登记的文件或落点，拒绝任意路径。

        白名单 = 模型库行 path、下载历史 file_path / dest_dir、活动任务 dest_dir 与
        dest_dir/filename，外加 realpath 落在 reference_dir 内的路径（契约 v1.1 第 2 条，
        参考图 items 行的 path 即用于此；该分支提前走，不依赖下载历史等实例状态）。
        归一化用 normcase(normpath(abspath))，Windows 下大小写与尾分隔符不影响匹配；
        不解析符号链接（打开的是登记时那个位置）——参考图分支例外，用 realpath 防链接逃逸。
        """
        raw = str(path or "").strip()
        if not raw:
            return {"ok": False, "msg": "路径不能为空"}
        if len(raw) > 4096:
            return {"ok": False, "msg": "路径过长"}
        if "\x00" in raw:
            return {"ok": False, "msg": "路径无效"}
        try:
            want = os.path.normcase(os.path.normpath(os.path.abspath(raw)))
        except Exception:
            return {"ok": False, "msg": "路径无效"}
        if self._path_in_reference_dir(raw):
            return self._reveal_allowed(raw)
        allowed = set()

        def add(p):
            if not isinstance(p, str) or not p.strip() or "\x00" in p:
                return
            try:
                allowed.add(os.path.normcase(os.path.normpath(os.path.abspath(p.strip()))))
            except Exception:
                pass

        for row in list(getattr(self, "model_rows", []) or []):
            if isinstance(row, dict):
                add(row.get("path"))
        try:
            history = self.dl.get_history()
        except Exception:
            history = []
        for row in history or []:
            if not isinstance(row, dict):
                continue
            add(row.get("file_path"))
            dest, name = row.get("dest_dir") or "", row.get("filename") or ""
            if dest:
                add(dest)
                if name:
                    add(os.path.join(dest, name))
        for task in list(getattr(getattr(self, "dl", None), "tasks", []) or []):
            dest = getattr(task, "dest_dir", "") or ""
            if dest:
                add(dest)
                name = getattr(task, "filename", "") or ""
                if name:
                    add(os.path.join(dest, name))
        if want not in allowed:
            return {"ok": False, "msg": "路径未登记，拒绝打开"}
        return self._reveal_allowed(raw)

    def _reveal_allowed(self, raw):
        """存在性检查 + 打开目录 + 结果整形（登记白名单与参考图白名单共用的出口）。"""
        target = os.path.abspath(raw)
        if not os.path.exists(target):
            return {"ok": False, "msg": "路径已不存在（可能已移动或删除）"}
        result = self.open_in_folder(target)
        if not isinstance(result, dict):
            return {"ok": False, "msg": "打开目录失败"}
        if result.get("ok"):
            result = dict(result)
            result["path"] = target
        return result

    def _path_in_reference_dir(self, raw):
        """realpath 是否落在参考图根目录内（v1.1 第 2 条）。

        两侧都过 realpath：junction/符号链接解析后才判「内」，盘内链接指向根外的一律不算；
        cfg 未就绪（裸 Api）时按不在处理，走原登记白名单。"""
        cfg = getattr(self, "cfg", None)
        try:
            root = os.path.realpath(reference_library.reference_root(
                cfg if isinstance(cfg, dict) else None))
            real = os.path.realpath(os.path.abspath(str(raw or "")))
        except Exception:
            return False
        prefix = os.path.normcase(root.rstrip(os.sep) + os.sep)
        return os.path.normcase(real).startswith(prefix)

    def set_download_order(self, task_ids):
        ok=self.dl.reorder_tasks(task_ids)
        return {"ok":ok,"msg":"队列顺序已保存；前面的等待任务优先，正在下载的任务不中断" if ok else "排序请求无效，任务未改变"}

    def dl_action(self, action, filenames=None, task_ids=None):
        """下载任务动作的唯一后端入口；批量调用返回逐项统计，旧调用方按真值判断仍兼容。"""
        action = str(action or "").strip()
        if action == "remove_completed":
            return self.dl.clear_completed()
        if action == "clear_done":
            self.dl.clear_finished()
            return True
        if action == "save":
            return self.dl.save_tasks()
        base = action[:-4] if action.endswith("_all") else action
        if base not in ("start", "pause", "retry", "remove", "archive"):
            return False
        try:
            all_tasks = list(self.dl.tasks)
        except TypeError:
            all_tasks = []
        if action.endswith("_all"):
            tasks = all_tasks
        elif task_ids is not None:
            wanted = {str(item) for item in task_ids} if isinstance(task_ids, (list, tuple, set)) else set()
            tasks = [t for t in all_tasks if t.id in wanted]
        else:
            names = {str(item) for item in (filenames or [])}
            tasks = [t for t in all_tasks if t.filename in names]
        if (base in ("start", "retry")
                and not str((getattr(self, "cfg", None) or {}).get("api_key") or "").strip()
                and (not tasks or any(not (t.info or {}).get("direct") for t in tasks))):
            return False

        result = {"ok": True, "action": action, "requested": len(tasks),
                  "changed": 0, "skipped": 0, "failed": 0, "items": [],
                  "staggered": False, "stagger_seconds": 0.0, "delayed": 0}
        eligible = []
        if base == "retry":
            for t in tasks:
                if t.status in (downloader.ST_ERROR, downloader.ST_CANCELED):
                    eligible.append(t)
                else:
                    result["skipped"] += 1
                    result["items"].append({"id": t.id, "filename": t.filename, "ok": False,
                                            "skipped": True, "reason": "仅失败或已取消任务可重试"})
            result["staggered"] = len(eligible) > DL_RETRY_STAGGER_THRESHOLD
            if result["staggered"]:
                result["stagger_seconds"] = DL_RETRY_STAGGER_SECONDS
            for index, t in enumerate(eligible):
                delay = (index // 2) * DL_RETRY_STAGGER_SECONDS if result["staggered"] else 0
                try:
                    if delay > 0:
                        self.dl.retry_task(t, delay=delay)
                        result["delayed"] += 1
                    else:
                        self.dl.retry_task(t)
                    result["changed"] += 1
                    result["items"].append({"id": t.id, "filename": t.filename, "ok": True,
                                            "skipped": False, "delay_s": delay})
                except Exception as exc:
                    result["failed"] += 1
                    result["items"].append({"id": t.id, "filename": t.filename, "ok": False,
                                            "skipped": False, "reason": str(exc)[:120]})
            return result

        ensure_workers = False
        for t in tasks:
            status = getattr(t, "status", "")
            if base == "start":
                if status == downloader.ST_ERROR:
                    self.dl.retry_task(t)
                    result["changed"] += 1
                elif status == downloader.ST_PAUSED:
                    self.dl.resume_task(t)
                    result["changed"] += 1
                elif status == downloader.ST_PENDING:
                    ensure_workers = True
                    result["changed"] += 1
                else:
                    result["skipped"] += 1
                    result["items"].append({"id": t.id, "filename": t.filename, "ok": False,
                                            "skipped": True, "reason": "当前状态无需开始"})
            elif base == "pause":
                if status in (downloader.ST_DONE, downloader.ST_ERROR, downloader.ST_CANCELED, downloader.ST_PAUSED):
                    result["skipped"] += 1
                    result["items"].append({"id": t.id, "filename": t.filename, "ok": False,
                                            "skipped": True, "reason": "当前状态不能暂停"})
                    continue
                self.dl.pause_task(t)
                result["changed"] += 1
            elif base == "remove":
                try:
                    removed = self.dl.remove_task(t)
                    if isinstance(removed, dict) and removed.get("ok") is False:
                        result["failed"] += 1
                        result["items"].append({"id": t.id, "filename": t.filename, "ok": False,
                                                "skipped": False, "reason": str(removed.get("msg") or "移除失败")})
                    else:
                        result["changed"] += 1
                except Exception as exc:
                    result["failed"] += 1
                    result["items"].append({"id": t.id, "filename": t.filename, "ok": False,
                                            "skipped": False, "reason": str(exc)[:120]})
            elif base == "archive":
                if status not in (downloader.ST_DONE, downloader.ST_ERROR, downloader.ST_CANCELED):
                    result["skipped"] += 1
                    result["items"].append({"id": t.id, "filename": t.filename, "ok": False,
                                            "skipped": True, "reason": "仅已结束任务可移入历史"})
                    continue
                try:
                    removed = self.dl.remove_task(t, cleanup_partial=False)
                    if isinstance(removed, dict) and removed.get("ok") is False:
                        result["failed"] += 1
                        result["items"].append({"id": t.id, "filename": t.filename, "ok": False,
                                                "skipped": False, "reason": str(removed.get("msg") or "移入历史失败")})
                    else:
                        result["changed"] += 1
                except Exception as exc:
                    result["failed"] += 1
                    result["items"].append({"id": t.id, "filename": t.filename, "ok": False,
                                            "skipped": False, "reason": str(exc)[:120]})
        if ensure_workers:
            self.dl._ensure_workers()
        return result

    # ---------------- 模型管理 ----------------
    def _mark_models_dirty(self, reason=""):
        """模型列表与磁盘不再一致：只置位，扫描交给模型页（不在下载线程里全量 walk）。"""
        self._mm_dirty = True
        self._mm_dirty_reason = str(reason or "")

    def _task_visibility_warning(self, path):
        """收尾后落点可见性：模型管理/ComfyUI 看不到时返回提示；只警告，不移动、不加根。"""
        try:
            target = os.path.abspath(str(path or ""))
            if not target or not os.path.isfile(target):
                return ""
            # 模型列表只扫描配置的模型目录；comfyui_models_root 不在里面（除非用户自己加了），
            # 所以在 ComfyUI 根里的文件 ComfyUI 看得见、列表却看不到 —— 必须分开判。
            roots = [item["path"] for item in self._model_roots_with_status()
                     if item.get("status") == "ok"]
            if any(path_util.is_within(root, target) for root in roots):
                return ""
            comfy = str(self.cfg.get("comfyui_models_root") or "").strip()
            if comfy and os.path.isdir(comfy) and path_util.is_within(os.path.abspath(comfy), target):
                return "文件在 ComfyUI 模型根内，但不在模型管理目录：ComfyUI 可能可见，模型列表看不到"
            return "文件不在模型管理/ComfyUI 目录内：下载完成，但模型列表和 ComfyUI 可能都看不到"
        except Exception:
            return ""

    def scan_models(self):
        """后台扫描；返回立即，进度/结果轮询 get_scan_state"""
        if self.mm_scan_state["running"]:
            return {"started": False}
        # 与资源库扫描互斥：两者都是全量 walk 磁盘，并发会互拖（同 migrate_data_storage 的跨功能占用检查）
        if getattr(self, "_lib_scan_st", {}).get("running"):
            return {"started": False, "msg": "资源库扫描进行中"}
        self.mm_scan_state = {"running": True, "rows": [], "msg": "", "roots": []}
        self._scan_cancel = threading.Event()
        scan_job, scan_queued, _acquired = self._job_gate_start(
            "scan", "scan_models", "扫描模型目录", 0, self.mm_scan_state)
        self.mm_scan_state["queued"] = scan_queued

        def work():
            cancelled = False
            self._mm_dirty = False   # 扫描开始即清脏位；失败在 except 里恢复，下次进入模型页重试
            _cover_missing_clear()   # 扫描可能补/删封面；负缓存必须先失效再探测
            import name_alias
            try:
                if not self._job_gate_wait("scan", scan_job, self.mm_scan_state):
                    return
                with_status = self._model_roots_with_status()
                if not with_status:
                    # 没有显式 models_dir(s) 时，_models_roots 仍可能保留有效的 ComfyUI 根；
                    # 同时兼容只提供 _models_roots 的旧调用方/测试替身。
                    with_status = [{"path": root, "status": "ok", "error": ""}
                                   for root in self._models_roots() if os.path.isdir(root)]
                # 不可达根直接进状态，不中断其他根
                self.mm_scan_state["roots"] = list(with_status)
                files = []
                for item in with_status:
                    if not self._job_pause_wait(scan_job):
                        cancelled = True
                        break
                    if self._scan_cancel.is_set():
                        cancelled = True
                        break
                    if item.get("status") != "ok":
                        continue
                    try:
                        files.extend(model_manager.scan_models(item["path"]))
                    except Exception:
                        continue
                hidden = set(self.cfg.get("hidden_model_folders", []))
                show_root = self.cfg.get("show_root_models", True)
                files = [f for f in files if model_filters.folder_visible(f["rel"], self.cfg)]
                # 根目录可能互相嵌套（例如 models_dir=<ComfyUI models>\loras，同时并入 ComfyUI 根）：
                # 同一个文件只保留一行，否则模型列表条数与占用会翻倍。
                seen_paths, unique = set(), []
                for f in files:
                    key = os.path.normcase(os.path.abspath(f.get("path") or ""))
                    if key in seen_paths:
                        continue
                    seen_paths.add(key)
                    unique.append(f)
                files = unique
                rows = []
                old_cache = getattr(self, '_model_scan_cache', {})
                new_cache = {}
                alias_stats = {}
                for index, f in enumerate(files):
                    if not self._job_pause_wait(scan_job):
                        cancelled = True
                        break
                    if self._scan_cancel.is_set():
                        cancelled = True
                        break
                    if index % 32 == 0:
                        self.mm_scan_state['msg'] = '读取模型信息：%d / %d' % (index, len(files))
                    info_path = model_manager.find_info_file(f["path"])
                    try:
                        stat = os.stat(info_path) if info_path else None
                        folder = os.path.dirname(f["path"])
                        if folder not in alias_stats:
                            alias_stats[folder] = name_alias.sidecar_stats(folder)
                        alias_mtime, alias_size = name_alias.sidecar_stat_in(alias_stats[folder], f["path"])
                        signature = (f.get('mtime'), f.get('size'), info_path,
                                     stat.st_mtime_ns if stat else 0, stat.st_size if stat else 0,
                                     alias_mtime, alias_size)
                    except OSError:
                        signature = None
                    cached = old_cache.get(f['path'])
                    if signature is not None and cached and cached[0] == signature:
                        row = dict(cached[1], _folder_rel=f['rel'])
                        # has_cover 来自磁盘（具名封面或示例帧首图），封面增删不一定改模型/信息文件签名
                        row['has_cover'] = bool(model_manager.find_cover(f["path"]) or self._images_dir_first(f["path"]))
                        rows.append(row)
                        new_cache[f['path']] = (signature, row)
                        continue
                    meta = {}
                    if info_path:
                        try:
                            with open(info_path, "r", encoding="utf-8") as fh:
                                meta = json.load(fh)
                        except Exception:
                            meta = {}
                    v = meta.get("version")
                    ver = v.get("name", "") if isinstance(v, dict) else (v or "")
                    tw = meta.get("trainedWords") or meta.get("trained_words") \
                        or meta.get("trigger_words") or []
                    _cre = meta.get("creator")
                    if isinstance(_cre, dict):
                        _cre = _cre.get("username") or _cre.get("name") or ""
                    _cre = str(_cre or "").strip()
                    category, category_source = model_filters.model_category(meta.get("type") or (meta.get("model").get("type") if isinstance(meta.get("model"),dict) else ""), f["path"])
                    # 行级封面标记：瀑布流「仅看有图/无图」筛选用；find_cover 命中具名封面，示例帧回退序号最小那张
                    has_cover = bool(model_manager.find_cover(f["path"]) or self._images_dir_first(f["path"]))
                    rows.append({
                        "_folder_rel": f['rel'],
                        "type_filter": category, "type_source": category_source,
                        "path": f["path"], "name": f["name"], "size": f["size"],
                        "_path_key": os.path.normcase(os.path.abspath(str(f["path"]))),
                        "mtime": f.get("mtime") or 0,
                        "type": meta.get("type", ""),
                        "base": meta.get("baseModel") or meta.get("base_model", ""),
                        "ver": ver,
                        "verId": meta.get("versionId") or meta.get("version_id", ""),
                        "modelId": meta.get("modelId") or meta.get("model_id", ""),
                        "url": meta.get("url", ""),
                        "trainedWords": tw,
                        "civitai_name": meta.get("name", ""),
                        "name_zh": str(name_alias.read_sidecar(f["path"]).get("name_zh") or "") if alias_mtime else "",
                        "has_cover": bool(_cover_for(f["path"])),
                        "author": _cre,
                        "has_cover": has_cover,
                        "info": meta,
                    })
                    new_cache[f['path']] = (signature, rows[-1])
                self._model_scan_cache = new_cache
                self._model_inventory = rows
                self._apply_model_visibility()
                self._model_index_cache = None
                self._model_index_key = None
                self._model_index_rows = None
                if cancelled:
                    self.mm_scan_state["msg"] = "扫描已取消"
                    return
                self._model_index_sync()
                _cover_index_save()
                self._save_model_scan_snapshot()
                self._storage_report_cache = {}
                self.mm_scan_state["msg"] = "扫描完成：%d 个模型（共 %d 个）" % (len(self.mm_scan_state['rows']), len(rows))
                try:
                    self._automation_fire("scan.finished",
                                          {"path": "", "name": "", "count": len(rows),
                                           "mtime": int(time.time())})
                except Exception:
                    pass
            except Exception as e:
                self.mm_scan_state["msg"] = "扫描失败: %s" % e
                self._mm_dirty = True   # 失败保留脏位：下次进入模型页自动重试
            finally:
                self.mm_scan_state["running"] = False
                cancelled = cancelled or bool(self.mm_scan_state.get("cancelled"))
                self._job_gate_finish(
                    "scan", scan_job,
                    "cancelled" if cancelled else
                    ("failed" if "失败" in str(self.mm_scan_state.get("msg") or "") else "done"),
                    self.mm_scan_state.get("msg"))

        threading.Thread(target=work, daemon=True).start()
        return {"started": True, "queued": scan_queued, "job_id": scan_job,
                "msg": "已排队，前面任务完成后开始扫描" if scan_queued else ""}

    def _model_scan_cache_path(self):
        return os.path.join(config.APP_DIR, MODEL_SCAN_CACHE_NAME)

    def _model_scan_roots_key(self):
        return [os.path.normcase(os.path.abspath(str(item))) for item in self._models_roots()]

    def _load_model_scan_snapshot(self):
        """启动时载入上次扫描行；先展示，脏位让模型页随后后台校准。

        只接受同一组模型根的快照；根变化、文件损坏、版本不符一律忽略，绝不让缓存
        替代真实扫描结果。缓存行里的 info 来自本地 sidecar，不包含凭据。
        """
        path = self._model_scan_cache_path()
        try:
            if not os.path.isfile(path) or os.path.getsize(path) > MAX_MODEL_SCAN_CACHE_BYTES:
                return False
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError, TypeError):
            return False
        if not isinstance(data, dict) or data.get("version") != MODEL_SCAN_CACHE_VERSION:
            return False
        roots = data.get("roots")
        if not isinstance(roots, list) or [str(item) for item in roots] != self._model_scan_roots_key():
            return False
        items = data.get("items")
        if not isinstance(items, list) or not items:
            return False
        cache, rows = {}, []
        for item in items:
            if not isinstance(item, list) or len(item) != 2:
                continue
            signature, row = item
            if not isinstance(signature, list) or not isinstance(row, dict):
                continue
            model_path = str(row.get("path") or "")
            if not model_path:
                continue
            cache[model_path] = (tuple(signature), row)
            rows.append(row)
        if not rows:
            return False
        self._model_scan_cache = cache
        self._model_inventory = rows
        self._apply_model_visibility()
        self._mm_dirty = True
        self.mm_scan_state["msg"] = "已载入上次扫描结果，后台校准中"
        return True

    def _save_model_scan_snapshot(self):
        """扫描成功后原子落盘；失败只影响下次启动速度，不影响本次扫描结果。"""
        if getattr(self, "dl", None) is None:
            return False   # 测试/轻量 API 替身没有完整实例，不往仓库目录写快照
        try:
            cache = getattr(self, "_model_scan_cache", None)
            if not isinstance(cache, dict) or not cache:
                return False
            items = []
            for _path, entry in cache.items():
                if not isinstance(entry, tuple) or len(entry) != 2:
                    continue
                signature, row = entry
                if not isinstance(row, dict):
                    continue
                items.append([list(signature), row])
            if not items:
                return False
            return config._save_json_atomic(self._model_scan_cache_path(), {
                "version": MODEL_SCAN_CACHE_VERSION,
                "saved_at": int(time.time()),
                "roots": self._model_scan_roots_key(),
                "items": items,
            })
        except Exception:
            return False

    def _apply_model_visibility(self):
        source = getattr(self, '_model_inventory', None)
        if source is None:
            source = self.model_rows
        visible = model_filters.visibility_predicate(self.cfg)
        roots = [r.replace('\\', '/').rstrip('/') for r in self._models_roots()]
        def relative(row):
            if '_folder_rel' in row:
                return row['_folder_rel']
            path = row.get('path', '').replace('\\', '/')
            root = next((r for r in roots if path.lower().startswith(r.lower() + '/')), '')
            return path[len(root)+1:] if root else path
        self._model_inventory = source
        self.model_rows = source
        if not hasattr(self, 'mm_scan_state'):
            self.mm_scan_state = {'running': False, 'msg': '', 'rows': []}
        self.mm_scan_state['rows'] = [row for row in source if visible(relative(row))]

    def get_scan_state(self):
        """轻量轮询状态（不含行数据，避免桥接传输大对象卡死）"""
        return {"running": self.mm_scan_state["running"],
                "msg": self.mm_scan_state["msg"],
                "total": len(self.mm_scan_state["rows"]),
                "dirty": bool(getattr(self, "_mm_dirty", False)),
                "roots": list(self.mm_scan_state.get("roots") or [])}

    def _download_history_index(self):
        """已完成下载的落盘路径 -> {stamp, size, count}，按下载历史 revision 缓存。

        只认 status=done 且哈希校验不是 mismatch 的历史行；路径按 normcase+abspath
        匹配（relocate 会同步更新历史行 file_path）。同一文件重复下载取最新一次并记录
        成功次数，供「重下过的模型」筛选；不直接改扫描缓存快照。
        """
        downloader_obj = getattr(self, "dl", None)
        if downloader_obj is None:
            return {}
        revision = getattr(downloader_obj, "history_revision", None)
        cached = getattr(self, "_download_history_cache", None)
        if (revision is not None and isinstance(cached, tuple) and cached[0] is downloader_obj
                and cached[1] == revision):
            return cached[2]
        index = {}
        try:
            history = downloader_obj.get_history()
        except Exception:
            return index
        for row in history or []:
            if not isinstance(row, dict) or row.get("status") != "done":
                continue
            if row.get("verification_status") == "mismatch":
                continue
            try:
                stamp = float(row.get("finished_at") or row.get("updated_at") or 0)
            except (TypeError, ValueError):
                continue
            if stamp > 1e12:
                stamp /= 1000.0
            if stamp <= 0:
                continue
            path = row.get("file_path") or os.path.join(row.get("dest_dir") or "", row.get("filename") or "")
            if not path:
                continue
            key = os.path.normcase(os.path.abspath(str(path)))
            try:
                size = int(float(row.get("total") or 0))
            except (TypeError, ValueError):
                size = 0
            item = index.get(key)
            if item is None:
                index[key] = {"stamp": stamp, "size": max(0, size), "count": 1}
            else:
                item["count"] += 1
                if stamp > item["stamp"]:
                    item["stamp"] = stamp
                    item["size"] = max(0, size)
        if revision is not None:
            self._download_history_cache = (downloader_obj, revision, index)
        return index

    @staticmethod
    def _trusted_download_time(hist, row):
        """返回 (可信历史完成时间, 是否检测到下载后文件被改/被替换)。"""
        if not hist:
            return 0.0, False
        stamp = float(hist.get("stamp") or 0)
        hist_size = int(hist.get("size") or 0)
        try:
            row_size = int(row.get("size") or 0)
        except (TypeError, ValueError):
            row_size = 0
        if hist_size > 0 and row_size > 0 and hist_size != row_size:
            return 0.0, True
        try:
            mtime = float(row.get("mtime") or 0)
        except (TypeError, ValueError):
            mtime = 0.0
        if mtime > 1e12:
            mtime /= 1000.0
        if mtime > 0 and stamp > 0 and mtime > stamp + DOWNLOAD_HISTORY_MTIME_SKEW_SECONDS:
            return 0.0, True
        return stamp, False

    def _scan_rows_payload(self):
        """资源库精简行（内部共用）：网页/扩展/插件读到的字段保持一份定义。

        downloaded_at 在读取时从下载历史动态合入（而不是写进扫描缓存快照），
        新下载/重下/移动后无需等待重新扫描即可看到可信下载时间；没有历史记录的
        旧文件回退到文件 mtime，并用 downloaded_src 标明来源。历史记录与当前
        文件大小/修改时间明显冲突时视为下载后被替换，同样回退 mtime。
        """
        history_index = self._download_history_index()
        rows = []
        for r in self.mm_scan_state.get('rows', self.model_rows):
            path = r.get("path", "")
            mtime = r.get("mtime") or 0
            path_key = r.get("_path_key") or (os.path.normcase(os.path.abspath(str(path))) if path else "")
            hist = history_index.get(path_key) if path_key else None
            hist_stamp, replaced = self._trusted_download_time(hist, r)
            rows.append({
                "path": path, "name": r.get("name", ""),
                "size": r.get("size", 0), "mtime": mtime,
                "downloaded_at": hist_stamp if hist_stamp else mtime,
                "downloaded_src": "history" if hist_stamp else ("mtime" if mtime else ""),
                "downloaded_replaced": replaced,
                "downloaded_redownloaded": bool(hist and int(hist.get("count") or 0) > 1),
                "type": r.get("type", ""), "base": r.get("base", ""),
                "type_filter": r.get("type_filter") or model_filters.model_category(r.get("type"), r.get("path"))[0],
                "type_source": r.get("type_source", ""),
                "ver": r.get("ver", ""), "verId": r.get("verId", ""),
                "modelId": r.get("modelId", ""), "url": r.get("url", ""),
                "trainedWords": r.get("trainedWords", []),
                "civitai_name": r.get("civitai_name", ""),
                "name_zh": r.get("name_zh", ""),
                "has_cover": bool(r.get("has_cover", False)),
                "author": r.get("author", ""),
                "update": r.get("update", ""), "hash": r.get("hash", ""),
            })
        return rows

    def get_scan_rows(self):
        """精简行数据，以 JSON 字符串返回（规避 js_api 大 list 转换问题）"""
        return json.dumps(self._scan_rows_payload(), ensure_ascii=False)

    def get_scan_library_page(self, offset=0, limit=80, query="", type_filter="", sort="recent"):
        """资源库分页：搜索/类型/排序在服务端做，扩展弹层不再一次拉 20k 行。

        返回 {ok,total,offset,limit,rows,types}；rows 与 get_scan_rows 同形，
        旧桌面端没有这个方法时调用方会退回 get_scan_rows 全量读取。
        """
        all_rows = self._scan_rows_payload()
        rows = list(all_rows)

        def type_of(row):
            return str(row.get("type_filter") or row.get("type") or "未知")

        q = str(query or "").strip().lower()
        want_type = str(type_filter or "").strip()
        if want_type:
            rows = [row for row in rows if type_of(row) == want_type]
        if q:
            def haystack(row):
                words = row.get("trainedWords")
                word_text = " ".join(str(w) for w in words) if isinstance(words, list) else ""
                parts = [row.get("name"), row.get("civitai_name"), row.get("path"), row.get("base"),
                         row.get("author"), word_text, type_of(row)]
                return " ".join(str(part) for part in parts if part).lower()
            rows = [row for row in rows if q in haystack(row)]

        if sort == "name":
            rows.sort(key=lambda row: str(row.get("civitai_name") or row.get("name") or row.get("path") or "").casefold())
        elif sort == "size":
            rows.sort(key=lambda row: int(row.get("size") or 0), reverse=True)
        else:
            rows.sort(key=lambda row: int(row.get("downloaded_at") or row.get("mtime") or 0), reverse=True)

        all_types = sorted({type_of(row) for row in all_rows if type_of(row)})
        try:
            offset = max(0, int(offset))
        except (TypeError, ValueError):
            offset = 0
        try:
            limit = max(1, min(200, int(limit)))
        except (TypeError, ValueError):
            limit = 80
        total = len(rows)
        return {"ok": True, "total": total, "offset": offset, "limit": limit,
                "rows": rows[offset:offset + limit], "types": all_types}

    def get_model_detail(self, path):
        """Bounded metadata/preview cache; invalidate on sidecar, cover or gallery changes."""
        try:
            base=os.path.splitext(path)[0];info=model_manager.find_info_file(path);cover=model_manager.find_cover(path)
            assets=[p for p in (path,info,cover) if p]
            # 上游缓存只扫历史 .images；本 fork 的摊平帧/视频也必须进入签名，
            # 否则补帧新增、修改或删除后详情会继续命中旧 JSON。
            assets.extend(fp for fp,_kind,_idx in example_media.collect(path) if os.path.isfile(fp))
            stamp=(getattr(self,'cfg',{}).get('api_key',''),self._site_base(),
                   bool(getattr(self,'cfg',{}).get('cache_detail_images',True)),
                   tuple((p,os.stat(p).st_mtime_ns,os.stat(p).st_size) for p in assets if os.path.isfile(p)))
            cache=getattr(self,'_model_detail_cache',None)
            if cache is None:self._model_detail_cache=cache={}
            cached=cache.get(path)
            if cached and cached[0]==stamp:
                self._remember_gallery_detail(path,json.loads(cached[1]).get('covers',[]))
                return cached[1]
            result=self._get_model_detail_uncached(path)
            if len(result)<2_000_000:
                if len(cache)>=12:cache.pop(next(iter(cache)))
                cache[path]=(stamp,result)
            return result
        except (OSError,ValueError,TypeError):return self._get_model_detail_uncached(path)

    def _get_model_detail_uncached(self, path):
        """模型详情（C 站风格二级界面）：完整 info + 封面画廊"""
        info = {}
        info_path = model_manager.find_info_file(path)
        if info_path:
            try:
                with open(info_path, "r", encoding="utf-8") as f:
                    info = json.load(f)
            except Exception:
                info = {}
        if not isinstance(info,dict):info={}
        info=_json_safe(info)
        # 字段归一化：扁平 json（trained_words/trigger_words）→ 全结构 trainedWords
        if info and not info.get("trainedWords"):
            info["trainedWords"] = info.get("trained_words") or info.get("trigger_words") or []
        images = info.get("images") or []
        images=[x if isinstance(x,dict) else {} for x in images] if isinstance(images,list) else []
        for image in images:
            if not isinstance(image.get('meta'),dict):image['meta']={}
        if info:info['images']=images

        def _img_prompt(idx):
            """按 C 站 images 序号取 (正面, 负面) 提示词（下载图按 image_%02d 命名，一一对应）"""
            try:
                if 0 <= idx < len(images):
                    meta = images[idx].get("meta") or {}
                    return meta.get("prompt") or "", meta.get("negativePrompt") or ""
            except Exception:
                pass
            return "", ""

        def _local_img_prompt(fp):
            """从本地图片文件读元数据（PNG tEXt 的 parameters / A1111 格式）。
            返回 (正面, 负面)，无元数据返回 (None, None)"""
            try:
                from PIL import Image
                with Image.open(fp) as im:
                    params = (im.info or {}).get("parameters") or (im.info or {}).get("prompt") or ""
                if not params:
                    return None, None
                neg = ""
                p = params
                if "\nNegative prompt:" in p:
                    head, rest = p.split("\nNegative prompt:", 1)
                    p = head
                    neg = rest.split("\n")[0].strip() if rest else ""
                return p.strip(), neg
            except Exception:
                return None, None

        covers = []
        # 本地帧：摊平后是窝里的 `<主干>_image_NN.*`，存量还可能是 `<主干>.images/image_NN.*`。
        # 两种形状一起收、同序号新形状优先 —— 用户决定不搬家，只认新形状会让老模型的详情整片空白。
        base = os.path.splitext(path)[0]
        img_files = [r[0] for r in example_media.collect(path, kinds=(example_media.IMAGE,))]
        cover = model_manager.find_cover(path)
        video_idx = {i for i, img in enumerate(images) if _is_video_entry(img)}

        # 视频项的 image_XX.jpg 只是该视频自己的首帧静图（补帧落的 imageUrl 首帧、前端抓帧回传都写这个名），
        # 不是一张独立图帧：既不占本地序号、也不选成封面，只喂给它自己的 poster。
        # 三处判定曾各写一份且口径不一（fn[6:8] 遇三位数序号就落空），现在统一收进模块级 _frame_slot。
        still_files, local_poster = [], {}
        for fp in img_files:
            k = _frame_slot(fp)
            if k in video_idx:
                local_poster.setdefault(k, fp)
            else:
                still_files.append(fp)
        if still_files:
            cover = still_files[0]
        elif cover and _frame_slot(cover) in video_idx:
            cover = None   # 视频首帧只作为 poster，不再重复成独立静帧
        # 本地优先：本地已落盘的帧先出，同序号 info 的远程 URL 不再出现（避免同帧重复）。
        # 按序号精确匹配而不是按张数计数；一个编号名都对不上才退回按位置猜。
        local_img_slots = {k for k in map(_frame_slot, still_files) if k >= 0}
        if not local_img_slots:
            fb = (set(range(len(still_files))) if still_files
                  else ({0} if (cover and os.path.exists(cover)) else set()))
            # 按位置猜出来的槽位不许认领视频帧，否则补帧刚落盘（默认开启的首次打开就会落）
            # 就把视频从 covers 里挤掉——第二次打开详情看不到视频，正是这个改动要修的空白反面。
            local_img_slots = {k for k in fb if k not in video_idx}
        if cover and os.path.exists(cover):
            try:
                from PIL import Image
                import io
                import base64 as _b64
                im = Image.open(cover).convert("RGB")
                im.thumbnail((512, 512))
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=85)
                _p, _n = _local_img_prompt(cover)
                if _p is None:
                    _p, _n = _img_prompt(0)
                covers.append({"type": "image", "b64": _b64.b64encode(buf.getvalue()).decode(),
                               "local": True, "local_path": cover,
                               "prompt": _p, "negative": _n})
            except Exception:
                pass
        # 本地 images 目录其余图补入（文件名 image_%02d → 序号匹配 prompt；视频首帧不重复出图）
        for fp in still_files[1:]:
            try:
                if os.path.realpath(fp) == os.path.realpath(cover):
                    continue
                from PIL import Image
                import io as _io
                import base64 as _b64
                im = Image.open(fp).convert("RGB")
                im.thumbnail((512, 512))
                buf = _io.BytesIO()
                im.save(buf, "JPEG", quality=82)
                idx = _frame_slot(fp)
                _p, _n = _local_img_prompt(fp)
                if _p is None:
                    _p, _n = _img_prompt(idx)
                covers.append({"type": "image", "b64": _b64.b64encode(buf.getvalue()).decode(),
                               "local": True, "local_path": fp,
                               "prompt": _p, "negative": _n})
            except Exception:
                pass
        # 追加 C 站 URL 图（跳过本地已占的序号 + url 去重）
        for i, img in enumerate(images[:20]):
            if i in local_img_slots:
                continue
            u = img.get("url")
            if not u:
                continue
            is_video = _is_video_entry(img)
            if any(c.get("url") == u or c.get("orig_url") == u for c in covers):
                continue
            if is_video:
                # 视频项：url 优先本地落盘的 video_XX.mp4（file:/// 离线可播），否则远程 mp4 直链；
                # 绝不进 PIL/缩略图管线，也绝不把 mp4 当图片 URL 交出去（<img> 收到 video/mp4 字节永不解码）。
                # poster 三级：本地 image_XX.jpg（补帧/前端抓帧落的首帧）→ info 的 imageUrl → 空。
                # 以前只认 imageUrl，而真实库的老 info 根本没有这个字段，于是详情主图与缩略图双双空白，
                # 只有 hover 把视频播起来才看得见画面。抓帧回传（save_model_video_poster）补的就是这一级。
                poster_b64 = ""
                pfp = local_poster.get(i)
                if pfp:
                    pb = self._cover_thumb(path, pfp, _DETAIL_THUMB_W, 0, None)
                    if pb:
                        poster_b64 = "data:image/jpeg;base64," + pb
                local_video = _find_local_video(base, i + 1)
                local_uri = _file_uri(local_video)
                remote_poster = self._remote_frame_thumb(_still_poster_url(img) or None, _DETAIL_THUMB_W)
                covers.append({"type": "video", "url": local_uri or u, "local": bool(local_uri),
                               "local_path": local_video,
                               "poster": poster_b64 or remote_poster,
                               "prompt": (img.get("meta") or {}).get("prompt") or "",
                               "negative": (img.get("meta") or {}).get("negativePrompt") or "",
                               "orig_url": u})
            else:
                # width/height 不用在这里重复：下面 `c.update(image_gallery.generation(image, ...))`
                # 会把 info 的 width/height/image_id 一并挂上（image_gallery.py:289），
                # read_bytes 的防上采样就靠那个值。曾在此手动补一份，属重复实现。
                # 磁盘已有这一档就内联给前端，第一屏不再回源；未命中交给前端 get_cover_b64
                # 正常补图并落盘（这里不再重复排后台入盘，否则同一帧会被取两次）。
                cached_thumb = self._url_thumb_b64(u, _DETAIL_THUMB_W)
                covers.append({"type": "image", "url": u,
                               "thumb": ("data:image/jpeg;base64," + cached_thumb) if cached_thumb else "",
                               "prompt": (img.get("meta") or {}).get("prompt") or "",
                               "negative": (img.get("meta") or {}).get("negativePrompt") or "",
                               "orig_url": img.get("url") or ""})
        import image_gallery
        for c in covers:
            idx = 0
            if c.get('local_path'):
                match = re.search(r'image_(\d+)', os.path.basename(c['local_path']), re.I)
                if match:idx = int(match.group(1))-1
            else:
                idx = next((i for i,image in enumerate(images) if image.get('url')==c.get('url')), -1)
            image = images[idx] if 0<=idx<len(images) else {}
            c.update(image_gallery.generation(image,c.get('local_path'),site_base=self._site_base()))
            if isinstance(c.get('meta',{}).get('comfyPrompt'),dict):
                c['prompt']=c['meta'].get('prompt') or '';c['negative']=c['meta'].get('negativePrompt') or ''
            if (c.get('local_path') and c.get('type') != 'video'
                    and not re.search(r'image_\d+',os.path.basename(c['local_path']),re.I)
                    and c.get('metadata_source')=='C站模型信息缓存'):
                c['metadata_source']='模型缓存首图参数；自定义封面可能不对应'
        covers=self._remember_gallery_detail(path,covers)
        # 顺手把窝里缺的示例帧排进后台补帧（开关关/本地已齐/已有任务 → 不起线程；失败只记状态）
        # 没起来的原因要留痕：前端只轮询 get_images_autofill_state，拿不到这里的返回值，
        # 否则「开关关了 / 磁盘不足 / 目录被拒」在界面上和「这个模型没示例图」长得一模一样。
        try:
            _fill = self._start_images_autofill(path, "detail")
            self._autofill_registry()["last_reason"] = "" if _fill.get("started") else _fill.get("reason", "")
        except Exception:
            pass
        return json.dumps(_json_safe({
            "ok": True,"path": path,"name": os.path.basename(path),"info": info,"covers": covers,
        }),ensure_ascii=False,allow_nan=False)

    def _gallery_detail_stamp(self,path,covers):
        import image_gallery
        info=model_manager.find_info_file(path)
        try:
            st=os.stat(info);info_stamp=(st.st_mtime_ns,st.st_size)
        except (OSError,TypeError):info_stamp=None
        return (getattr(self,'cfg',{}).get('api_key',''),info_stamp,tuple(image_gallery.source_revision(c) for c in covers))

    def _remember_gallery_detail(self,path,covers):
        from collections import OrderedDict
        import hashlib
        covers=_json_safe(covers);stamp=self._gallery_detail_stamp(path,covers)
        for c,revision in zip(covers,stamp[2]):
            c['source_revision']=hashlib.sha256((revision+repr(stamp[1])).encode()).hexdigest()
        cache=getattr(self,'_gallery_detail_cache',None)
        if cache is None:cache=OrderedDict();self._gallery_detail_cache=cache
        key=os.path.normcase(os.path.abspath(path));cache[key]={'covers':covers,'stamp':stamp};cache.move_to_end(key)
        while len(cache)>32:cache.popitem(last=False)
        return covers

    def _gallery_item(self, path, index, history_id=''):
        if not isinstance(index,int) or isinstance(index,bool) or index<0:raise ValueError('图片索引无效')
        cache=getattr(self,'_gallery_detail_cache',{});key=os.path.normcase(os.path.abspath(path))
        cached=cache.get(key) if not history_id else None
        if cached and cached['stamp']==self._gallery_detail_stamp(path,cached['covers']):
            if index>=len(cached['covers']):raise ValueError('图片已不存在')
            return cached['covers'][index]
        detail = json.loads(self.get_history_detail(history_id) if history_id else self.get_model_detail(path))
        covers=detail.get('covers') or []
        if not detail.get('ok') or not isinstance(index,int) or isinstance(index,bool) or index<0 or index>=len(covers):
            raise ValueError('图片已不存在，请重新打开详情')
        return covers[index]

    def get_gallery_cached(self,path,index,history_id='',allow_local=True):
        """仅准备用户之前查看过的本地高清缓存，不访问网络或预下载其他图片。"""
        import image_gallery
        try:
            item=self._gallery_item(path,index,history_id)
            # 必须按当前显示档去读：preview() 现在把结果写进 ':w1440q80' 这档的键里，
            # 而这里原来不带 tier，等于查另一个键位——查看过多少次都命不中，"秒开本地缓存"整条快路径空转。
            width,quality=_gallery_display_tier(self.cfg)
            full=image_gallery.cache_load(item,self.cfg,'preview',image_gallery.cache_tier(width,quality))
            local_ready=bool(allow_local and self.cfg.get('cache_original_images') is True and item.get('local_path') and os.path.isfile(item['local_path']))
            if not isinstance(full,dict) or not full.get('ok') or not full.get('b64'):
                # 老缓存（无档位后缀）继续可用；但超过 1MB 的旧预览先按显示档重编码：
                # 那是老代码按 4096/q94 从原图存的，查看器秒开却仍在传几 MB 的大图。
                legacy=image_gallery.cache_load(item,self.cfg,'preview')
                legacy_ok=isinstance(legacy,dict) and bool(legacy.get('ok')) and bool(legacy.get('b64'))
                legacy_size=len(str(legacy.get('b64') or ''))*3//4 if legacy_ok else 0
                if legacy_ok and legacy_size<=_DISPLAY_CACHE_MIGRATE_BYTES:
                    full=legacy
                else:
                    if local_ready:
                        try:full=_gallery_preview(item,self.cfg)
                        except Exception:full=None
                    elif self.cfg.get('cache_original_images') is True:
                        # 远程图完整看过一次后 gallery_cache 里已有原图字节：离线重编码，
                        # get_gallery_cached 的「绝不访问网络」契约不变。
                        try:source=image_gallery.cache_load(item,self.cfg,'original')
                        except Exception:source=None
                        if source:
                            try:full=_gallery_preview(item,self.cfg,_source_original_bytes=source)
                            except Exception:full=None
                    if (not isinstance(full,dict) or not full.get('ok') or not full.get('b64')) and legacy_ok:
                        full=legacy   # 重编码失败（如原图超 image_max_mb）别把原本能看的图判死
            if not isinstance(full,dict) or not full.get('ok') or not full.get('b64'):
                # 没有本地原图、也没有可离线重编码的原图缓存时，绝不在后台请求 CDN。
                return {'ok':False,'cached':False}
            metadata=image_gallery.cache_load(item,self.cfg,'metadata')
            # 源图内嵌参数也在高清预览缓存中；没有数据时不假装已获取在线信息。
            if not isinstance(metadata,dict) or not metadata.get('ok'):
                metadata={'ok':True,'meta':full.get('meta') or {},'resources':full.get('resources') or [],'metadata_source':full.get('metadata_source')} if full.get('meta') or full.get('resources') else None
            return {'ok':True,'full':{**full,'cache_hit':True},'metadata':metadata}
        except Exception:return {'ok':False,'cached':False}

    def get_gallery_image(self, path, index, history_id=''):

        # image_gallery 抛的 ValueError 文案本来就是给用户看的（视频/超时/超体积），
        # 一律并成「图片读取失败」会把「这是视频，请用播放入口」这种关键信息抹掉。
        try:
            return _gallery_preview(self._gallery_item(path, index, history_id), self.cfg)
        except ValueError as e:
            msg = str(e) or ''
            if msg:
                return {'ok': False, 'msg': msg}
            return {'ok': False, 'msg': '图片读取失败；在线图片可能无权限或网络不可用，可打开 C站原图页'}
        except Exception:
            return {'ok': False, 'msg': '图片读取失败；在线图片可能无权限或网络不可用，可打开 C站原图页'}

    def get_gallery_metadata(self,path,index,history_id=''):
        import image_gallery
        try:
            item=self._gallery_item(path,index,history_id)
            persisted=image_gallery.cache_load(item,self.cfg,'metadata')
            if isinstance(persisted,dict) and persisted.get('ok') and (persisted.get('meta') or persisted.get('resources')):return {**persisted,'metadata_cache_hit':True}
            result=image_gallery.generation(item,item.get('local_path'),site_base=self._site_base());result['online_metadata']=False
            image_id=item.get('image_id')
            if str(image_id or '').isdigit() and '自定义封面' not in item.get('metadata_source',''):
                cache=getattr(self,'_gallery_metadata_cache',None)
                if cache is None:cache={};self._gallery_metadata_cache=cache
                import hashlib
                cache_id=(str(image_id),hashlib.sha256(str(self.cfg.get('api_key','')).encode()).hexdigest())
                cached=cache.get(cache_id);now=time.monotonic()
                if cached and now-cached[0]<600:online=cached[1]
                else:
                    proxy=self.cfg.get('proxy_address') if self.cfg.get('proxy_enabled') else None
                    client=civitai_api.CivitaiAPI(self.cfg.get('api_key',''),timeout=10,proxy=proxy,verify=self.cfg.get('ssl_verify',True),site_base=self.cfg.get('site_domain',''))
                    try:online=client.get_image_metadata(image_id)
                    except Exception:online={}
                    if len(cache)>=256:cache.pop(next(iter(cache)))
                    cache[cache_id]=(now,online)
                if online:
                    fresh=image_gallery.generation(online,site_base=self._site_base())
                    result['meta']={**result['meta'],**fresh['meta']}
                    if fresh['resources']:result['resources']=fresh['resources']
                    if fresh['meta'] or fresh['resources']:result['metadata_source']='C站图片接口（withMeta=true）';result['online_metadata']=True
            if not result.get('meta') and not result.get('resources'):
                result['metadata_note']='缓存没有图片 ID，无法按图查询 C站；原图或本地缓存也未记录生成参数。可同步模型信息或打开 C站原图页查看。' if not image_id else 'C站未返回可读取的生成参数：可能未保存、当前账户不可见或在线查询失败。'
            result=_json_safe({'ok':True,**result})
            if result.get('meta') or result.get('resources'):image_gallery.cache_store(item,self.cfg,'metadata',result)
            return result
        except Exception:return {'ok':False,'msg':'生成数据不可用，保留原图参数；可打开 C站原图页查看'}

    def share_model_card(self, path, labels=None, preview_thumbs=None):
        """Render A-layout locally; never claim clipboard success without a successful write."""
        import base64, model_share, image_gallery
        try:
            detail=json.loads(self.get_model_detail(path))
            if not detail.get('ok'):return {'ok':False}
            cover=None
            if detail.get('covers'):
                preview=self.get_gallery_image(path,0)
                if preview.get('ok') and preview.get('b64'):cover=base64.b64decode(preview['b64'],validate=True)
            safe={key:str((labels or {}).get(key,'—'))[:160] for key in ('noDescription','noLink','downloadModel')}
            previews=[]
            supplied={}
            for entry in (preview_thumbs or [])[:4]:
                if isinstance(entry,dict) and isinstance(entry.get('b64'),str) and len(entry['b64'])<=1_400_000:
                    supplied[entry.get('index')]=entry['b64']
            # Prefer already loaded previews. Only missing auxiliary images may request
            # a 160px thumbnail, concurrently and within a shared short budget.
            missing=[];ordered={}
            for index,item in enumerate((detail.get('covers') or [])[1:5],1):
                try:
                    thumb=item.get('b64') or supplied.get(index)
                    if thumb:ordered[index]=base64.b64decode(thumb,validate=True);continue
                    url=item.get('url','')
                    if self.cfg.get('cache_detail_images',True):
                        for size in (160,256,512,1024):
                            cached=self._detail_cache_path(url,size)
                            if os.path.isfile(cached):
                                with open(cached,'rb') as f:ordered[index]=f.read(1_000_000)
                                break
                    if index not in ordered and url:missing.append((index,url))
                except (OSError,ValueError,TypeError):continue
            if missing:
                from concurrent.futures import ThreadPoolExecutor,wait
                pool=ThreadPoolExecutor(max_workers=4,thread_name_prefix='share-preview')
                jobs={pool.submit(self.get_cover_b64,url,160,timeout=2):index for index,url in missing}
                done,_=wait(jobs,timeout=2.4)
                for job in done:
                    try:
                        thumb=job.result()
                        if isinstance(thumb,str) and thumb:ordered[jobs[job]]=base64.b64decode(thumb,validate=True)
                    except Exception:pass
                pool.shutdown(wait=False,cancel_futures=True)
            previews=[ordered[i] for i in sorted(ordered)]
            data=model_share.render(detail,cover,self.cfg.get('model_share_theme','dark'),safe,previews,font_config={key:self.cfg.get(key) for key in ('ui_font','ui_font_stack','ui_font_scripts')})
            controller=getattr(self,'_window_appearance_controller',None)
            form=getattr(getattr(controller,'window',None),'native',None)
            copied=bool(form is not None and image_gallery.copy_clipboard_image(data,form.Handle.ToInt64()))
            return {'ok':True,'copied':copied,'b64':base64.b64encode(data).decode('ascii')}
        except Exception:return {'ok':False}

    def copy_gallery_image(self, path, index, history_id=''):
        import image_gallery,base64
        try:
            controller=getattr(self,'_window_appearance_controller',None)
            form=getattr(getattr(controller,'window',None),'native',None)
            if form is None:return {'ok':False,'msg':'当前模式请使用网页图片复制'}
            owner=form.Handle.ToInt64()
            # 复制必须按原图档取字节：这里若复用 get_gallery_image（已接显示档），
            # 剪贴板里就是一张 C站转码过的 ≤1440px 图，和「保存来源图片」的承诺对不上。
            preview=image_gallery.preview(self._gallery_item(path,index,history_id),self.cfg)
            if not preview.get('ok') or not preview.get('b64'):return {"ok":False,"msg":"图片未加载，无法复制"}
            result=image_gallery.copy_clipboard_image(base64.b64decode(preview['b64'],validate=True),owner)
            return {"ok":bool(result),"msg":"当前图片已复制，可直接粘贴" if result else "系统剪贴板不可用，可改用保存图片"}
        except Exception:return {"ok":False,"msg":"图片复制失败，可改用保存图片"}

    def save_gallery_image(self, path, index, history_id=''):
        import image_gallery
        try:
            item=self._gallery_item(path,index,history_id)
            data,fmt,w,h,original=image_gallery.read_bytes(item,self.cfg)
            if fmt == 'VIDEO':
                # read_bytes 对视频源不再进 PIL（视频字节解码不出图片，之前是下完 19MB 才报错）。
                # 这里必须挡在 ext 映射前：'VIDEO' 不在映射表里， KeyError 会被下面并成通用失败文案。
                return {'ok': False, 'msg': '当前帧是视频，不能按图片保存；可让模型自动补帧下载 mp4，或用「打开 C站原图页」保存'}
            if not webview.windows:return {'ok':False,'msg':'浏览器模式请使用“保存当前预览”或 C站原图页下载'}
            ext={'JPEG':'jpg','PNG':'png','WEBP':'webp','GIF':'gif'}[fmt]
            name=os.path.splitext(os.path.basename(path or 'image'))[0]+'_image_'+str(index+1)+'.'+ext
            result=webview.windows[0].create_file_dialog(webview.SAVE_DIALOG,save_filename=name,file_types=('图片 (*.'+ext+')',))
            if not result:return {'ok':False,'canceled':True,'msg':'已取消保存'}
            target=result[0] if isinstance(result,(list,tuple)) else result
            # 显式选择覆盖由系统保存对话框确认，先写临时文件避免中途留下损坏图片。
            import tempfile
            fd,tmp=tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(target)),prefix='.cft-image-',suffix='.tmp')
            try:
                with os.fdopen(fd,'wb') as f:f.write(data)
                os.replace(tmp,target)
            finally:
                if os.path.exists(tmp):os.unlink(tmp)
            return {'ok':True,'msg':'已保存原图片' if original else '已保存历史预览图（原图不可用）'}
        except Exception:return {'ok':False,'msg':'图片保存失败，请检查网络、文件权限或打开原图页下载'}

    def rename_detail_to_civitai(self, path, preview=True):
        try:
            if not os.path.isfile(path):return {'ok':False,'msg':'模型文件不存在'}
            info_path=model_manager.find_info_file(path)
            if not info_path:return {'ok':False,'msg':'缺少 C站信息，请先识别模型信息'}
            with open(info_path,encoding='utf-8') as f:info=json.load(f)
            new,msgs=model_manager.rename_to_civitai(path,info,dry_run=bool(preview),clean_rules=self.cfg.get('rename_clean_rules') or '', include_version=self.cfg.get('filename_include_version',False))
            if not preview and new!=path:
                self._relocate_model(path,new)
                for row in self.model_rows:
                    if row.get('path')==path:row['path']=new;row['name']=os.path.basename(new)
            return {'ok':True,'old_path':path,'path':new,'same':new==path,'msg':'；'.join(msgs)}
        except Exception:return {'ok':False,'msg':'改名失败，请检查名称冲突或文件权限；不会改动其他模型'}

    def set_model_cover(self, path, img_path, img_url=""):
        """把图片设为模型缩略图；在线取图仍落模型窝，所有写盘均过 junction 守卫。"""
        try:
            import os as _os
            import io
            from PIL import Image, ImageOps
            if not path or not _os.path.isfile(path):
                return {"ok": False, "msg": "模型文件不存在"}
            base, _ = _os.path.splitext(path)
            mdir = _os.path.dirname(_os.path.abspath(path))
            if not _fill_root_writable(mdir):
                return {"ok": False, "msg": "模型目录是符号链接/junction 或不可写，已拒绝"}
            cached_data=None
            if (not img_path or not _os.path.exists(img_path)) and img_url:
                # 先复用画廊原图缓存；未命中才按本地代理链路落一张带归属的在线封面。
                import image_gallery
                cached_data=image_gallery.cache_load({'url':img_url},self.cfg,'original')
                if cached_data:
                    try:
                        with Image.open(io.BytesIO(cached_data)) as cached: cached.verify()
                    except Exception: cached_data=None
                if not cached_data:
                    dl = _os.path.join(mdir, _os.path.basename(base) + "_image_cover.png")
                    if _is_reparse_path(dl) or _os.path.islink(dl):
                        return {"ok": False, "msg": "在线图片落点是符号链接/junction，已拒绝"}
                    okd = _download_image(img_url, dl,
                                          proxy=self.cfg.get("proxy_address") if self.cfg.get("proxy_enabled") else None,
                                          verify=self.cfg.get("ssl_verify", True), cfg=self.cfg)
                    if not okd:
                        return {"ok": False, "msg": "在线获取这张图失败（网络/代理问题），稍后再试"}
                    img_path = dl
            if cached_data is not None:
                source=io.BytesIO(cached_data)
            else:
                if not img_path or not _os.path.exists(img_path):
                    return {"ok": False, "msg": "图片文件不存在"}
                idir = _os.path.abspath(img_path)
                bimg = _os.path.abspath(base + ".images")
                same_dir = _os.path.normcase(_os.path.dirname(idir)) == _os.path.normcase(mdir)
                in_imgs = _os.path.normcase(idir).startswith(_os.path.normcase(bimg + _os.sep))
                if not (same_dir or in_imgs):
                    return {"ok": False, "msg": "图片不在该模型目录内，已拒绝"}
                source=img_path
            with Image.open(source) as original:
                image = ImageOps.exif_transpose(original).convert('RGB')
            try:
                written = _write_cover_everywhere(path, image)
            finally:
                image.close()
            _cover_index_forget(path)
            _cover_memory_forget(self, path)
            if not written:
                return {"ok": False, "msg": "封面目标位置是符号链接/junction 或目录不可写，已拒绝"}
            for row in (getattr(self, '_model_inventory', None) or []) + (getattr(self, 'model_rows', None) or []):
                if row.get('path') == path:
                    row['has_cover'] = True
            names = "、".join(_os.path.basename(w) for w in written) or "无"
            return {"ok": True, "msg": "已更新缩略图：" + names, "cover": _cover_for(path) or written[0]}
        except Exception as e:
            return {"ok": False, "msg": "设置失败: %s" % str(e)[:120]}

    def get_local_img_b64(self, path, size=4096):
        """读取本地图片原图 → base64（用于复制图片到剪贴板）。超大图限制 4096px"""
        try:
            if not path or not os.path.exists(path):
                return json.dumps({"ok": False, "msg": "图片不存在"})
            from PIL import Image
            import io
            import base64 as _b64
            size = max(64, min(4096, int(size)))
            im = Image.open(path)
            if max(im.size) > size:
                im.thumbnail((size, size), Image.LANCZOS)
            buf = io.BytesIO()
            if im.mode in ("RGBA", "LA"):
                im.save(buf, "PNG")
            else:
                im = im.convert("RGB")
                im.save(buf, "JPEG", quality=95)
            return json.dumps({"ok": True,
                               "b64": _b64.b64encode(buf.getvalue()).decode(),
                               "mime": "image/png" if im.mode in ("RGBA", "LA") else "image/jpeg"})
        except Exception as e:
            return json.dumps({"ok": False, "msg": str(e)})

    def check_app_update(self):
        """Read official stable release metadata; never download or execute an updater."""
        import app_updates
        try:
            proxy=self.cfg.get('proxy_address') if self.cfg.get('proxy_enabled') else None
            opener=civitai_api.build_opener(proxy,verify=self.cfg.get('ssl_verify',True))
            return app_updates.check(APP_VERSION,opener)
        except Exception:return {'ok':False}

    def get_version(self):
        """当前软件版本号（关于弹窗/更新说明用）"""
        return json.dumps({"ok": True, "version": APP_VERSION}, ensure_ascii=False)

    def cleanup_img_cache(self, preview=True):
        """清理示例图产物：把下载的示例帧（摊平后的 `<主干>_image_NN.*` 与历史 `<主干>.images/`）
        **移入回收站**。preview=True 只统计；False 执行。封面缩略图（<主干>.png / preview.* / 旧 cover.*）不受影响。

        删得掉的判据是「这个文件名归属于同目录里真实存在的某个权重」：只有 `<主干>_image_*` 前缀
        对得上同目录的 `<主干>.safetensors/.ckpt...` 才算帧。少了这条，摊平后的清理会连手工放的
        图片一起删——那是用户的东西，不是缓存。"""
        roots = self._models_roots() or []
        dirs = []
        loose = []
        total_size = 0
        model_exts = (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".onnx", ".gguf", ".sft")
        for root in roots:
            if not root or not os.path.isdir(root):
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                stems = {os.path.splitext(f)[0] for f in filenames
                         if f.lower().endswith(model_exts)}
                for f in filenames:
                    if not any(example_media.is_frame_of(f, s) for s in stems):
                        continue
                    fp = os.path.join(dirpath, f)
                    try:
                        if _is_reparse_path(fp) or os.path.islink(fp):
                            continue   # 链接指向别处：删它等于删别人的文件
                        sz = os.path.getsize(fp)
                    except OSError:
                        continue
                    loose.append({"path": fp, "size": sz})
                    total_size += sz
                for d in list(dirnames):
                    if example_media.is_legacy_images_dir(d):
                        fp = os.path.join(dirpath, d)
                        try:
                            sz = sum(os.path.getsize(os.path.join(r, f))
                                     for r, _, fs in os.walk(fp) for f in fs)
                        except Exception:
                            sz = 0
                        dirs.append({"path": fp, "size": sz})
                        total_size += sz
                        dirnames.remove(d)  # 不深入该缓存目录
        if preview:
            return json.dumps({"ok": True, "count": len(dirs) + len(loose), "size": total_size,
                               "dirs": dirs, "files": loose},
                              ensure_ascii=False)
        # 移入回收站，不是 os.remove/rmtree：示例媒体要 VPN + CDN 才能重新拿到，而这里的入口在
        # 设置页（一键），判错一次就该还能反悔。摊平后帧是散在模型目录里的**文件**，
        # 一旦硬删就是直接删掉用户库里的东西，比删一个缓存目录严重得多。
        removed, failed = 0, []
        for p in [d["path"] for d in dirs] + [f["path"] for f in loose]:
            try:
                if posix_compat.IS_WINDOWS:
                    ok = bool(_recycle_to_trash([p]))
                else:
                    ok = bool(posix_compat.trash([p]))
            except Exception:
                ok = False
            if ok:
                removed += 1
            else:
                failed.append(os.path.basename(str(p)))
        msg = ("已移入回收站" if removed and not failed else
               "%d 项没能移入回收站，文件原样保留" % len(failed) if failed else "")
        return json.dumps({"ok": not failed, "removed": removed, "failed": len(failed),
                           "failed_names": failed[:20], "msg": msg}, ensure_ascii=False)

    def _info_images(self, path):
        """读该模型的 C 站信息文件，返回归一化后的 images[]（只保留 dict 项）。读不到 → []。"""
        info = {}
        try:
            info_path = model_manager.find_info_file(path)
            if info_path:
                with open(info_path, "r", encoding="utf-8") as f:
                    info = json.load(f)
        except Exception:
            return []
        if not isinstance(info, dict):
            return []
        images = info.get("images") or []
        return [x for x in images if isinstance(x, dict)] if isinstance(images, list) else []

    def download_all_images(self, path):
        """手动「下载全部示例图」到权重同窝（同步跑，前端轮询 get_img_dl_state 拿进度）。

        落盘命名与「已存在即跳过」的幂等语义和后台补帧共用同一套（_images_fill_targets / _images_fill_run）：
        静帧 image_%02d.<ext>，视频首帧 poster image_%02d.jpg + 原片 video_%02d.mp4（同序号）。
        视频判定走 _is_video_entry：老 info 没有 type 字段，只按 type 判会把 mp4 原片存成 image_XX.jpg，
        查看器再按静帧解码它 —— 这是「图片要 1 分钟甚至 5 分钟才加载」的根因之一。"""
        path = (path or "").strip()
        if not path or not os.path.exists(path):
            return json.dumps({"ok": False, "msg": "file not exists"})
        images = self._info_images(path)
        if not images:
            return json.dumps({"ok": False, "msg": "no images in info"})
        base = os.path.splitext(path)[0]
        out_dir = os.path.dirname(os.path.abspath(path))
        if not _fill_root_writable(out_dir):
            return json.dumps({"ok": False, "msg": "模型目录不可写，或是指向别处的链接，已拒绝"})
        quota = {}
        targets = _images_fill_targets(base, images, quota=quota)   # 手动「下载全部示例图」不受配额限
        pending = _fill_pending_targets(targets)
        # 已存在分两层数：规划阶段认出盘上有的（含历史 `<主干>.images/` 那份）不进清单，
        # 执行前那道幂等闸还会再挡掉排队之后刚落地的。只算后者会把"存量已经齐了"报成 0。
        existing = (int(quota.get("ready_stills") or 0) + int(quota.get("ready_videos") or 0)
                    + len(targets) - len(pending))
        # 进度分母把「盘上已有」算进去，否则存量齐全时前端看到的是 done 比 total 大。
        # downloaded 只计本次真正新下的字节；已存在的单列 existing，绝不计入新下载（前端据此如实报数）
        total = existing + len(pending)
        state = {"total": total, "done": existing, "downloaded": 0, "failed": 0}
        self._img_dl_state = state
        stats = _images_fill_run(path, pending, self.cfg, state=state,
                                 deadline_s=_fetch_deadline_s(self.cfg) * max(1, len(targets)))
        state["done"] = total
        state["existing"] = existing
        return json.dumps({"ok": True, "downloaded": stats["downloaded"], "existing": existing, "dir": out_dir,
                           "failed": stats["failed"], "skipped": stats["skipped"], "msg": stats["msg"]})

    def save_model_video_poster(self, path, index, data_b64):
        """前端 canvas 抓到的视频首帧 → 落盘成 `<主干>_image_XX.jpg`（与补帧同一命名约定）。

        老 info 没有 imageUrl 字段，而纯 stdlib 解不了 H.264 —— 能拿出首帧像素的只有浏览器。抓一次回传，
        之后详情与瀑布流都按本地静帧读，不再"只有播起来才看得见画面"。守卫与补帧同一条：目录必须是模型
        同层的 <名>.images、绝不跟随符号链接/junction、已有本地首帧不覆盖、统一重编码成 ≤640px 的 JPEG。"""
        try:
            path = (path or "").strip()
            if not path or not os.path.isfile(path):
                return {"ok": False, "msg": "模型文件不存在"}
            try:
                idx = int(index)
            except (TypeError, ValueError):
                return {"ok": False, "msg": "序号无效"}
            images = self._info_images(path)
            if idx < 0 or idx >= len(images) or not _is_video_entry(images[idx]):
                return {"ok": False, "msg": "该序号不是视频示例图，已拒绝"}
            b = str(data_b64 or "")
            if b.strip().lower().startswith("data:") and "," in b[:256]:
                b = b.split(",", 1)[1]
            import base64
            try:
                raw = base64.b64decode(b, validate=True)
            except Exception:
                return {"ok": False, "msg": "首帧数据不是合法 base64"}
            if not raw or len(raw) > 4 * 1024 * 1024:
                return {"ok": False, "msg": "首帧为空或超过 4MB"}
            import image_gallery
            if image_gallery.is_flat_image(raw):
                # 画布还没解出画面时 drawImage 端出来的是纯黑：这张图落盘就等于把「首帧空白」换成
                # 「首帧一块黑」，还会用「本地已有首帧不覆盖」把后端外壳取帧那条真出路永久挡死。
                return {"ok": False, "msg": "抓到的首帧是纯色（画布尚未解出画面），已丢弃"}
            import io
            from PIL import Image
            with Image.open(io.BytesIO(raw)) as im:
                if im.format not in ("JPEG", "PNG", "WEBP"):
                    return {"ok": False, "msg": "首帧格式不支持"}
                im = im.convert("RGB")
                im.thumbnail((640, 640))
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=82)
            out = buf.getvalue()
            base = os.path.splitext(path)[0]
            out_dir = os.path.dirname(os.path.abspath(path))
            if not _fill_root_writable(out_dir):
                return {"ok": False, "msg": "模型目录不可写，或是指向别处的链接，已拒绝"}
            dest = _frame_file(base, example_media.IMAGE, idx + 1, ".jpg")
            if _is_reparse_path(dest) or os.path.islink(dest):
                return {"ok": False, "msg": "首帧目标是指向别处的链接，已拒绝"}
            if os.path.isfile(dest) and os.path.getsize(dest) > 0:
                if not image_gallery.is_flat_image_file(dest):
                    return {"ok": True, "msg": "本地已有首帧，未覆盖", "path": dest}
                # 盘上这张是旧版留下的纯色图：来的是真像素就覆盖它，否则「不覆盖」这条幂等守卫
                # 会把用户永远锁在一块黑上——那正是本功能要修的症状。
            tmp = dest + ".tmp"
            created = False
            try:
                with os.fdopen(image_gallery.open_exclusive_tmp(tmp), "wb") as f:
                    created = True
                    f.write(out)
                os.replace(tmp, dest)
            except Exception:
                if created:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
                raise
            return {"ok": True, "msg": "首帧已保存到模型目录", "path": dest}
        except Exception as e:
            return {"ok": False, "msg": "保存首帧失败：%s" % str(e)[:80]}

    def _fill_examples_now(self, path, want_videos=True):
        """同步补齐示例图（重跑收尾专用）：目标、张数上限、目录守卫与后台补帧同一套，只是不等闸门。

        重跑接口要等「收尾真做完」才写完成标记，异步排队会让标记比图片先落，AI 据此误判成功
        （视频那段也是同一条理由同步跑的，见 _handle_dl_done 里的 repair 分支）。
        `want_videos=False`：mp4 已由 video 阶段负责，这里只补静帧与首帧，别把同一条视频拉两遍。"""
        if not self.cfg.get("images_dir_autofill"):
            return {"filled": False, "reason": "设置中已关闭自动补齐示例图"}
        limit = _max_images_per_model(self.cfg)
        if limit <= 0:
            return {"filled": False, "reason": "设置里「每个模型最多保存的示例图数」是 0，自动补齐不做"}
        if not path or not os.path.isfile(path):
            return {"filled": False, "reason": "模型文件不存在"}
        base = os.path.splitext(path)[0]
        out_dir = os.path.dirname(os.path.abspath(path))
        if not _fill_root_writable(out_dir):
            return {"filled": False, "reason": "模型目录不可写，或是指向别处的链接，已拒绝"}
        images = self._info_images(path)
        if not images:
            return {"filled": False, "reason": "模型信息里没有示例图"}
        quota = {}
        pending = _fill_pending_targets(_images_fill_targets(
            base, images, want_videos=want_videos, video_limit=_video_limit_per_model(self.cfg),
            image_limit=limit, quota=quota))
        if not pending:
            return {"filled": False, "reason": "本地帧已齐全", "total": len(images), "quota": quota}
        job = {"total": len(pending), "done": 0, "downloaded": 0, "failed": 0, "skipped": 0, "msg": ""}
        stats = _images_fill_run(path, pending, self.cfg, state=job,
                                 deadline_s=_fetch_deadline_s(self.cfg) * max(1, len(pending)))
        return {"filled": True, "dir": out_dir, "total": len(images), "quota": quota, **stats}

    def _autofill_registry(self):
        """补帧任务表：全局同时只允许 1 个任务（reg['current'] 是它的 key），后来的排进 reg['wait']。
        last_reason 记「这次为什么没补」，供只轮询进度的前端如实解释。"""
        reg = getattr(self, "_images_autofill", None)
        if reg is None:
            reg = {"lock": threading.Lock(), "current": "", "jobs": {}, "last_reason": "", "wait": []}
            self._images_autofill = reg
        return reg

    def _start_images_autofill(self, path, reason="detail", want_videos=True):
        """后台补帧入口（详情打开时自动调用，下载完成也走这里，也可由前端显式调用）。

        硬约束都在这里落：受 config.images_dir_autofill 开关控制；进程内同时只 1 个任务、任务内串行 1 张、
        后来的排进队尾；张数受 config.max_images_per_model 限（0 直接不补）；
        已存在的帧直接跳过（幂等，重复打开详情零成本）；落点是权重自己那个窝目录，它必须是真目录、
        可写、且不是重解析点（摊平后没有 `.images` 那层子目录可挡 junction，守卫挪到目录本身）；
        磁盘余量不足则跳过并写明原因；写失败只进任务状态，绝不影响当前查看。
        `want_videos=False` 用于 mp4 已由下载收尾的 video 阶段负责的场合，避免同一条视频拉两遍。"""
        try:
            path = (path or "").strip()
            if not self.cfg.get("images_dir_autofill"):
                return {"ok": True, "started": False, "reason": "设置中已关闭自动补齐示例图"}
            limit = _max_images_per_model(self.cfg)
            if limit <= 0:
                return {"ok": True, "started": False,
                        "reason": "设置里「每个模型最多保存的示例图数」是 0，自动补齐不做"}
            if not path or not os.path.isfile(path):
                return {"ok": False, "started": False, "reason": "模型文件不存在"}
            if getattr(self, "_storage_migrating", False):
                return {"ok": True, "started": False, "reason": "数据目录迁移中，暂不补帧"}
            base = os.path.splitext(path)[0]
            out_dir = os.path.dirname(os.path.abspath(path))
            if not _fill_root_writable(out_dir):
                return {"ok": False, "started": False, "reason": "模型目录不可写，或是指向别处的链接，已拒绝"}
            images = self._info_images(path)
            if not images:
                return {"ok": True, "started": False, "reason": "模型信息里没有示例图"}
            quota = {}
            pending = _fill_pending_targets(_images_fill_targets(
                base, images, want_videos=want_videos, video_limit=_video_limit_per_model(self.cfg),
                image_limit=limit, quota=quota))
            if not pending:
                return {"ok": True, "started": False, "reason": "本地帧已齐全",
                        "total": len(images), "quota": quota}
            key = os.path.normcase(os.path.abspath(path))
            reg = self._autofill_registry()
            with reg["lock"]:
                if reg["current"]:
                    # 闸门被占：排进队尾，等前一个跑完自动接手。批量下载时 5 个模型同时要求补帧，
                    # 全部「稍后再说」就等于什么都没补——这正是示例图只剩封面的另一半原因。
                    ap = os.path.abspath(path)
                    same = (key == reg["current"])
                    queued = False
                    if not same and ap not in [w[0] for w in reg["wait"]] \
                            and len(reg["wait"]) < _AUTOFILL_WAIT_MAX:
                        reg["wait"].append((ap, want_videos))
                        queued = True
                    tail = ("，就是这个模型正在补") if same else (
                        ("，已排到队尾" if queued else "，排队已满（%d 个）" % _AUTOFILL_WAIT_MAX))
                    return {"ok": True, "started": False, "queued": queued,
                            "reason": "已有补帧任务在跑（同时只做 1 个，不跟下载抢带宽）%s" % tail,
                            "current": reg["current"]}
                running = reg["jobs"].get(key)
                if running and not running.get("finished"):
                    return {"ok": True, "started": False, "reason": "该模型的补帧任务已在进行",
                            "total": running.get("total", 0)}
                job = {"path": path, "dir": out_dir, "total": len(pending), "done": 0, "downloaded": 0,
                       "failed": 0, "skipped": 0, "downscaled": 0, "msg": "", "cancel": threading.Event(),
                       "finished": False, "trigger": reason, "quota": quota}
                reg["jobs"][key] = job
                for stale in list(reg["jobs"])[:-32]:   # 只留最近 32 条进度（前端按 path 轮询，历史无需长存）
                    if reg["jobs"][stale].get("finished"):
                        reg["jobs"].pop(stale, None)
                reg["current"] = key
            threading.Thread(target=self._images_autofill_worker, args=(key, job, pending), daemon=True).start()
            return {"ok": True, "started": True, "total": len(pending), "dir": out_dir, "quota": quota}
        except Exception as e:
            return {"ok": False, "started": False, "reason": "补帧启动失败：%s" % str(e)[:80]}

    def _images_autofill_worker(self, key, job, pending):
        reg = self._autofill_registry()
        try:
            # fetch_deadline_s 是「单帧」预算：整个任务按帧数放大，超时后剩余帧不下载（下次打开继续，幂等）
            stats = _images_fill_run(job["path"], pending, self.cfg, state=job, cancel=job["cancel"],
                                     deadline_s=_fetch_deadline_s(self.cfg) * max(1, len(pending)))
            job["msg"] = stats["msg"] or "补帧完成"
        except Exception as e:
            job["msg"] = "补帧中断：%s" % str(e)[:80]
        finally:
            job["finished"] = True
            nxt = ""
            nxt_videos = True
            with reg["lock"]:
                if reg["current"] == key:
                    reg["current"] = ""
                while reg["wait"]:
                    cand, cand_videos = reg["wait"].pop(0)
                    ckey = os.path.normcase(os.path.abspath(cand))
                    if ckey == key or (reg["jobs"].get(ckey) or {}).get("finished"):
                        continue          # 这个模型本轮已经补过了
                    if not os.path.isfile(cand):
                        continue          # 排队期间被删/被移走，别为它起线程
                    nxt, nxt_videos = cand, cand_videos
                    break
            if nxt:
                try:
                    self._start_images_autofill(nxt, "queue", want_videos=nxt_videos)
                except Exception as e:
                    try:
                        self.log_error("images_autofill", "排队补帧启动失败（已跳过）: %s" % e)
                    except Exception:
                        pass

    def autofill_model_images(self, path):
        """RPC：把该模型缺的示例图排进后台补帧（开关关闭时直接返回原因）。"""
        result = self._start_images_autofill(path, "rpc")
        self._autofill_registry()["last_reason"] = "" if result.get("started") else result.get("reason", "")
        return json.dumps(result, ensure_ascii=False)

    def get_images_autofill_state(self, path=""):
        """RPC：补帧进度（JSON）。{ok, running, path, total, done, downloaded, failed, skipped, msg, reason}
        reason 说明「为什么没补」（开关关了 / 本地已齐 / 闸门被占 / 目录被拒），前端据此显示而不是静默不报。"""
        reg = self._autofill_registry()
        key = os.path.normcase(os.path.abspath(path)) if path else ""
        job = reg["jobs"].get(key) if key else (reg["jobs"].get(reg["current"]) if reg["current"] else None)
        if job is None:
            return json.dumps({"ok": True, "running": False, "total": 0, "done": 0,
                               "reason": reg.get("last_reason", ""),
                               "msg": "没有补帧任务"}, ensure_ascii=False)
        return json.dumps({"ok": True, "running": not job.get("finished"), "path": job.get("path", ""),
                           "dir": job.get("dir", ""), "total": job.get("total", 0), "done": job.get("done", 0),
                           "downloaded": job.get("downloaded", 0), "failed": job.get("failed", 0),
                           "skipped": job.get("skipped", 0), "downscaled": job.get("downscaled", 0),
                           "reason": job.get("reason", ""),
                           "quota": job.get("quota") or {},
                           "msg": job.get("msg", "")}, ensure_ascii=False)

    def cancel_images_autofill(self, path=""):
        """RPC：取消补帧（不传 path 取消当前任务）。已落盘的帧保留（幂等，下次接着补）。"""
        reg = self._autofill_registry()
        key = os.path.normcase(os.path.abspath(path)) if path else reg["current"]
        job = reg["jobs"].get(key)
        if not job:
            return json.dumps({"ok": True, "canceled": False, "msg": "没有正在进行的补帧任务"}, ensure_ascii=False)
        job["cancel"].set()
        return json.dumps({"ok": True, "canceled": True, "msg": "已请求取消，剩余帧不再下载"}, ensure_ascii=False)

    def wf_analyze_data(self, name, b64data):
        """drag-drop file: write base64 to temp then analyze"""
        import base64 as _b64
        import tempfile
        try:
            raw = _b64.b64decode(b64data or "")
            tmp = os.path.join(tempfile.gettempdir(), "cft_wf")
            os.makedirs(tmp, exist_ok=True)
            safe = os.path.basename((name or "wf_upload").replace("/", "_"))
            fp = os.path.join(tmp, safe)
            with open(fp, "wb") as f:
                f.write(raw)
            return self.analyze_workflow(fp)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "write fail: %s" % e})

    def get_img_dl_state(self):
        """图片批量下载进度（前端轮询）"""
        st = getattr(self, "_img_dl_state", None)
        return json.dumps(st or {"total": 0, "done": 0})

    # ---------------- 按类型分流（ComfyUI models 目录） ----------------
    _SNIFF_TIMEOUT_S = 10
    """单次嗅探请求的读超时（秒）。"""

    _SNIFF_BUDGET_S = 8
    """整次嗅探的总时限（秒，两段 Range 合起来算）。dl_enqueue_url_sync 是归档桥的同步入口，
    嗅探再慢也不能把入队请求拖成超时 —— 超预算直接放弃嗅探，退化为「只按类型映射」。"""

    _SNIFF_MAX_BYTES = 16 * 1024 * 1024
    """头部总读取上限（字节），并再被 model_routing.MAX_HEADER_SIZE 夹一次。
    实测 Pony SDXL 头 365KB、kohya LoRA 头 80KB，16MB 足够宽；上限只是「别被离谱的长度字段拖垮」。"""

    def _route_type_root(self, folder_key):
        """按类型覆盖的落点目录（route_type_dirs）：返回 (目录 or None, 错误文案)。

        没配置该类型 → (None, "")，沿用 `<comfyui_models_root>\\<类型key>`；
        配置了但目录不存在/不可写 → (None, 原因)，该类型不分流（绝不悄悄落回旧目录）。
        """
        import model_routing
        override = model_routing.normalize_type_dirs(self.cfg.get("route_type_dirs")).get(folder_key)
        if not override:
            return None, ""
        try:
            if os.path.isdir(override) and os.access(override, os.W_OK):
                return override, ""
        except OSError:
            pass
        return None, "未分流：%s 的指定目录不可用：%s（保持现有落盘）" % (folder_key, override)

    def _route_probe_dir(self, model_obj, version, f):
        """多文件空间预算的探测目录：该文件会分流到类型覆盖目录时探那个盘，否则探模型根。"""
        try:
            import model_routing
            if not self.cfg.get("route_by_type"):
                return ""
            decision = model_routing.classify((model_obj or {}).get("type"),
                                              (f or {}).get("type"),
                                              (version or {}).get("baseModel"))
            override = model_routing.normalize_type_dirs(
                self.cfg.get("route_type_dirs")).get(decision.folder or "")
            if override and os.path.isdir(override):
                return override
            return str(self.cfg.get("comfyui_models_root") or "")
        except Exception:
            return str(self.cfg.get("comfyui_models_root") or "") if self.cfg.get("route_by_type") else ""

    def _route_dest_dir(self, model_obj, version, f, base_name, create=True,
                        decision=None, allow_sniff=True):
        """算「模型本体该落进哪个嵌套类型目录」。

        开了 `route_model_group`（默认）是「一个模型一个窝」：
        `<comfyui_models_root>\\<类型key>\\<模型名>\\<文件名>`，权重与它的附属文件同窝同级；
        关掉逐字退回旧形状 `<comfyui_models_root>\\<类型key>\\<文件名主干>\\`。
        契约见 docs/route-model-group-contract.md。

        返回 (绝对落点 or None, 人类可读原因（含为什么没分流）, 判定来源）。硬约束：
        - 任何一步失败只降级成「不分流」：绝不抛异常、绝不阻塞入队、绝不让下载失败。
        - resolve_dest_dir 返回 None **不是错误**（类型目录不存在/不可写/同名占用）→ 保持现有落盘，
          并且绝不新建 `<类型key>` 目录（没被 folder_paths 注册的新目录只会变成垃圾目录）。
        - 建目录只在「分流成功」时做：`<类型key>` 已存在，建它下面的模型名目录是允许的。

        `decision` + `allow_sniff=False` 是给只读预测口用的（automation_api._plan_payload）：
        判定已算好就别再发 Range 请求。但落点必须走这一个函数——预测口另算一遍就和真实落盘
        分家了（2026-10-27 实战调演：plan 仍报旧平铺路径，同一文件既 in_library=true 又
        exists=false，等于让 AI 重复下载）。
        """
        try:
            # 用户显式选定的全局目标优先于自动分流：目标存在时绝不偷偷改到类型目录。
            # 目标缺失也不在这里回落——入队/预检会把它当阻断项，下载不会在错误目录里开始。
            # 这里直接读 cfg（不调 _download_target_state）：本方法是跨模块借用的唯一落点判定，
            # 干跑口只绑了这个函数与 cfg，不能要求它再造一个方法。
            target = str(self.cfg.get("download_target_dir") or "").strip()
            if target:
                if not os.path.isdir(target):
                    return (None, "未分流：下载目标文件夹不可用：%s（下载不会开始）" % target,
                            "target")
                return None, "已设置下载目标文件夹，按目标落盘（未分流）", "target"
            if not self.cfg.get("route_by_type"):
                return None, "未开启分流", "none"
            models_root = str(self.cfg.get("comfyui_models_root") or "").strip()
            if not models_root or not os.path.isdir(models_root):
                return None, "未开启分流（ComfyUI models 根目录未填写或不存在）", "none"
            import model_routing
            model_obj = model_obj if isinstance(model_obj, dict) else {}
            version = version if isinstance(version, dict) else {}
            f = f if isinstance(f, dict) else {}
            model_type = model_obj.get("type")
            file_type = f.get("type")
            base_model = version.get("baseModel")
            fname = str(f.get("name") or base_name or "")
            if decision is None:
                decision = model_routing.classify(model_type, file_type, base_model)
                # Checkpoint / Model 这一类 checkpoints 与 diffusion_models 分不清，才值得读文件头
                if allow_sniff and self._needs_header_probe(fname, file_type, decision):
                    header = self._sniff_safetensors_header(version, f)
                    if header:
                        decision = model_routing.classify(model_type, file_type, base_model, header)
            if not decision.folder:
                # 原因文案直接给人看：说清处理方式，不暴露内部配置键名
                return None, "未分流：%s（保持现有落盘，不猜目录）" % decision.reason, decision.source
            type_root, type_err = self._route_type_root(decision.folder)
            if type_err:
                return None, type_err, "type_dir"
            # 目录名跟模型文件名主干走（kurachi_mizuki\kurachi_mizuki.safetensors）：
            # 文件名已经过 download_name_mode / rename_clean_rules 清洗，比「模型名_版本名」干净得多
            # ——后者会得到 "Kurachi Mizuki - style [Anima Base] (Commission)_Anima Base v1.0" 这种
            # 带括号的长名，在 ComfyUI 下拉框里几乎读不了。没有文件名时才退回模型名+版本。
            stem = str(base_name or "").strip()
            # 长度守卫要按「真正会写出来的文件名」算：主干用 base_name，扩展名跟 C 站文件名
            ext = os.path.splitext(str(f.get("name") or base_name or ""))[1]
            final_name = (stem or os.path.splitext(str(f.get("name") or ""))[0]) + ext
            if self.cfg.get("route_model_group") is not False:
                dest, blocked, note = self._route_grouped_dest(
                    models_root, decision.folder, model_obj, version, stem, final_name,
                    f.get("sizeKB"), type_root=type_root)
            else:
                bundle = (model_routing.bundle_name_for(stem, "") if stem
                          else model_routing.bundle_name_for(model_obj.get("name") or "",
                                                             version.get("name") or ""))
                dest = model_routing.resolve_dest_dir(models_root, decision.folder, bundle,
                                                      type_root=type_root)
                note = ""
                # 落点原因要先落成变量：写成 `return None, (原因, 来源)` 会变成 2 元组，调用方解包直接炸
                blocked = ("未分流：%s，但 %s\\%s 不存在、不可写或被同名文件占用，"
                           "保持现有落盘（不新建类型目录）"
                           % (decision.reason, decision.folder, bundle))
            if not dest:
                return None, blocked, decision.source
            if create:
                try:
                    os.makedirs(dest, exist_ok=True)
                except OSError as e:
                    return None, "未分流：落点目录创建失败（%s）" % str(e)[:80], decision.source
            return (dest, "%s → %s%s" % (decision.reason, dest,
                                         ("（" + note + "）" if note else "")), decision.source)
        except Exception as e:
            try:
                self.log_error("route", "分流判定异常（已保持现有落盘）: %s" % e)
            except Exception:
                pass
            return None, "未分流：判定异常（%s）" % str(e)[:80], "none"

    _ROUTE_BUDGETS = ((80, 140), (80, 96), (48, 64), (24, 24))
    """超长时的收缩档位（模型窝段, 文件段）：先让窝内的目录名，再让窝名本身。
    第一个数与 model_routing.MODEL_FOLDER_MAX_BYTES 同值——那边是常量，这里要用它就得在
    类定义期 import，而 webui 对 model_routing 一律是函数内惰性 import，所以写死并留这句注解。
    第二个数只在「撞名退回窝内一文件一目录」时用得上（平铺时那层目录根本不存在）。
    宁可最后判「不分流」，也绝不为了塞进路径上限去改**文件名**——那是 model_naming 的事。"""

    def _route_grouped_dest(self, models_root, folder_key, model_obj, version, stem,
                            final_name, size_kb=None, type_root=None):
        """按模型分组的落点：`<类型目录>\\<模型窝>`，权重与它的附属文件直接躺在窝里。

        窝名 = 清洗过的 C 站模型名；窝内文件名照原样（`.civitai.info`/`.json`/封面/评论/
        示例帧 `<主干>_image_NN.*` 全部与权重同级），所以资源库里点一次模型就能看到图，
        不用再多钻一层。存量库里的 `<名>.images/` 子目录仍然能读（用户决定不搬家）。
        唯一性守卫见 _nest_slot_free：窝里同名的文件或侧车登记的是**别的版本**，才退回
        `<窝>\\<文件段_版本名>` 那一层，两个版本撞同一个文件名时谁也不会覆盖谁。
        `type_root` 非空时类型目录就是它（route_type_dirs 按类型覆盖），否则 `<models_root>\\<类型key>`。

        返回 (落点 or None, 一句完整的「未分流：…」原因 or None, 撞名说明)。
        只收缩目录名预算，绝不动文件名；拿不到模型名就不猜。
        """
        import model_routing
        model_name = str(model_obj.get("name") or "").strip()
        if not model_name:
            return None, ("未分流：拿不到 C 站模型名，不猜模型目录名，"
                          "保持现有落盘（关闭「按模型分组」可退回一文件一目录）"), ""
        model_id = str(model_obj.get("id") or version.get("modelId") or "").strip()
        if not model_id.isdigit():
            model_id = ""
        version_id = str(version.get("id") or "").strip()
        if not version_id.isdigit():
            version_id = ""
        too_long = ""
        for model_bytes, bundle_bytes in self._ROUTE_BUDGETS:
            segment = self._own_model_segment(
                models_root, folder_key,
                model_routing.bundle_name_for(model_name, "", max_bytes=model_bytes), model_id,
                type_root=type_root)
            nest, reason = model_routing.resolve_nest_dir(models_root, folder_key, segment,
                                                          type_root=type_root)
            if not nest:
                return None, "未分流：%s，保持现有落盘" % (reason or segment), ""
            dest = nest
            note = ""
            if not self._nest_slot_free(nest, final_name, version_id, size_kb,
                                        self._nest_shared_names(model_name)):
                # 撞名：窝里那一层同名东西属于别的版本，给它单独开一层（目录名带版本名，
                # 两个同名版本不会互相顶掉），绝不覆盖别人的文件或侧车。
                bundle = (model_routing.bundle_name_for(stem, version.get("name") or "",
                                                        max_bytes=bundle_bytes) if stem
                          else model_routing.bundle_name_for(model_name, version.get("name") or "",
                                                             max_bytes=bundle_bytes))
                dest, _model_dir, reason = model_routing.resolve_grouped_dest_dir(
                    models_root, folder_key, segment, bundle, type_root=type_root)
                if not dest:
                    return None, "未分流：%s，保持现有落盘" % (reason or bundle), ""
                note = "窝内已有别的版本的权重或模型级附属文件，这一份单独放 %s\\%s" % (
                    folder_key, os.path.relpath(dest, nest))
            if final_name and len(os.path.join(dest, final_name)) > model_routing.MAX_TOTAL_PATH_LEN:
                too_long = ("未分流：落点路径过长（模型根目录太深或模型名过长，超过 %d 字符），"
                            "保持现有落盘" % model_routing.MAX_TOTAL_PATH_LEN)
                continue
            return dest, None, note
        return None, too_long, ""

    _NEST_GUARD_SUFFIXES = (".civitai.info", ".cft.json", ".json", ".preview.png", ".preview.jpg",
                            ".preview.webp", _COMMENTS_SIDECAR_SUFFIX, ".images")
    """唯一性守卫要翻的附属名：窝里的侧车与 `<名>.images` 都按 `<权重主干>+后缀` 命名，
    权重文件名本身也一起算。少认一个就等于把别人的一份图或一份元数据直接覆盖掉。"""

    _EXT_SHARED_SIDECARS = (u"评论.txt", "example.json")
    """扩展归档通道写进「令牌目录」的通用名附属文件：名字不带权重主干，所以同一个模型的
    第二个版本平铺进窝就会覆盖第一个版本那份（评论/提示词都是**按版本**抓的）。
    桌面端自己写的对应物是 `<主干>_评论.txt`，天生带主干，不参与这条判定。"""

    def _nest_shared_names(self, model_name):
        """窝里「整个模型共用一个名字」的附属文件清单（扩展通道写的三个）。
        模型信息 txt 用模型名命名，清洗口径与扩展的 safeFsName 对齐（bundle_name_for 同一个口）。"""
        import model_routing
        out = list(self._EXT_SHARED_SIDECARS)
        cleaned = model_routing.bundle_name_for(model_name, "") if model_name else ""
        if cleaned and cleaned != "model":
            out.append(cleaned + ".txt")
        return out

    def _nest_slot_free(self, nest, final_name, version_id, size_kb=None, shared_names=()):
        """这个文件名能不能直接平铺进窝：没被占，或占着的东西登记的就是**同一个版本**。

        只读窝内一层、只翻 `<主干>` 相关的那几个名字，绝不递归扫盘。
        `shared_names` 是「整个模型共用一个名字」的附属文件（扩展通道写的 评论.txt/example.json/
        模型信息 txt）：主干名字一个都没被占、但这些在，说明窝里已经有别的版本归档过的痕迹，
        平铺下去会把它们覆盖掉，所以也算占。反过来，只要主干侧车登记的就是**本次这个版本**，
        就照旧平铺——不然同版本重下会多出第二份权重。
        侧车**登记了别的版本**就直接算占位，绝不再往下看字节数：同架构的两个版本大小经常
        一模一样，让字节数翻案就等于把守卫自己关掉（真机踩过，见下面的注释）。
        只有在「一个版本都读不出来」时（用户关了「生成元数据」或自己拷进来的文件）才用字节数
        兜一次：大小与 C 站这份一致就沿用老行为「原地跳过」，不一致就是同名不同货，另开一层。
        """
        name = str(final_name or "")
        stem = os.path.splitext(name)[0]
        if not stem:
            return True
        occupied = [os.path.join(nest, name)]
        occupied += [os.path.join(nest, stem + s) for s in self._NEST_GUARD_SUFFIXES]
        # 摊平后的示例帧也算占用：同主干的两个版本都往窝里写 `<主干>_image_01.jpg` 会互相覆盖，
        # 而帧没有 versionId 可判「是不是同一版」——只能一律算占位，让守卫去开单独一层。
        occupied += [fp for fp, _k, _i in example_media.collect(os.path.join(nest, name))]
        weight = occupied[0]
        if not any(os.path.lexists(p) for p in occupied):
            # 主干级全空 → 这一版从来没平铺进过窝；再看模型级通用名（别的版本归档留下的）
            return not any(os.path.isfile(os.path.join(nest, n)) for n in shared_names)
        if version_id:
            for suffix in (".civitai.info", ".json"):
                try:
                    with open(os.path.join(nest, stem + suffix), "r", encoding="utf-8") as fh:
                        meta = json.load(fh)
                except Exception:
                    continue
                got = self._meta_version_id(meta)
                if not got:
                    continue        # 这份侧车没登记版本（别的软件写的）：不算证据，继续找下一份
                if got == version_id:
                    return True
                # 侧车明说这份名字是**别的版本**的：这就是守卫要拦的那一件事。
                # 绝不许再往下走字节数兜底——同架构的两个版本大小经常一模一样
                # （2026-10-28 真机踩到：Add Detail - Slider 的 SDXL 与 Pony 两份都 5.20MB，
                #  走了兜底就变成「已存在，跳过」，用户以为下的是 Pony，实际手里是 SDXL）。
                return False
        if not os.path.isfile(weight):
            return False        # 占位的只有附属文件（图/封面/评论）而权重不在：不敢平铺
        try:
            want = int(float(size_kb) * 1024)
        except (TypeError, ValueError):
            return False
        if want <= 0:
            return False
        try:
            return os.path.getsize(weight) == want
        except OSError:
            return False

    def _own_model_segment(self, models_root, folder_key, segment, model_id, type_root=None):
        """同名模型窝的归属守卫：窝里登记的 C 站模型不是本次这个 → 追加模型 ID 另开一窝。

        只有「窝已存在 + 侧车读得出别人的 modelId」才改名；空窝、用户手建的目录、侧车读不出来
        一律按本模型的窝复用。绝不写标记文件，绝不递归深扫。
        """
        if not model_id:
            return segment
        base = type_root or os.path.join(models_root, folder_key)
        owner = self._model_folder_owner(os.path.join(base, segment))
        if owner and owner != model_id:
            return segment + "_" + model_id
        return segment

    _OWNER_PROBE_MAX = 16
    """归属守卫最多翻几个侧车文件：一个窝里的版本数量有限，超出去就当读不到，不为归属做全目录扫描。"""

    def _model_folder_owner(self, model_dir):
        """已存在模型窝 → 窝内一层侧车登记的 C 站 modelId；读不到返回空字符串。"""
        if not os.path.isdir(model_dir):
            return ""
        try:
            entries = sorted(os.listdir(model_dir))
        except OSError:
            return ""
        checked = 0
        for fn in entries:
            low = fn.lower()
            if not (low.endswith(".civitai.info") or low.endswith(".json")):
                continue
            checked += 1
            if checked > self._OWNER_PROBE_MAX:
                break
            try:
                with open(os.path.join(model_dir, fn), "r", encoding="utf-8") as fh:
                    meta = json.load(fh)
            except Exception:
                continue
            owner = self._meta_model_id(meta)
            if owner:
                return owner
        return ""

    @staticmethod
    def _meta_version_id(meta):
        """侧车元数据里登记的 C 站 versionId；读不出来返回 ""。

        与 `_meta_model_id` 同一套兼容口径，只是 `_match_version_id` 回答「是不是这一个版本」，
        这里要回答「这份侧车登记的是**哪一个**版本」——窝内唯一性守卫必须能分清
        「和我同版本」「和我是两个版本」「没登记」三种情况，把第二种误判成第一种就等于没守卫。
        """
        if not isinstance(meta, dict):
            return ""
        for key in ("version_id", "versionId"):
            if meta.get(key) is not None and str(meta[key]).strip().isdigit():
                return str(meta[key]).strip()
        inner = meta.get("version")
        if isinstance(inner, dict) and inner.get("id") is not None and str(inner["id"]).strip().isdigit():
            return str(inner["id"]).strip()
        return Api._meta_version_id(meta.get("info")) if isinstance(meta.get("info"), dict) else ""

    @staticmethod
    def _meta_model_id(meta):
        """侧车元数据里的 C 站 modelId（`.civitai.info` 写 modelId，`.json` 写 model_id，兼容嵌套）。"""
        if not isinstance(meta, dict):
            return ""
        for key in ("model_id", "modelId"):
            if meta.get(key) is not None and str(meta[key]).strip().isdigit():
                return str(meta[key]).strip()
        inner = meta.get("model")
        if isinstance(inner, dict) and inner.get("id") is not None and str(inner["id"]).strip().isdigit():
            return str(inner["id"]).strip()
        return Api._meta_model_id(meta.get("info")) if isinstance(meta.get("info"), dict) else ""

    def _needs_header_probe(self, fname, file_type, decision):
        """值不值得花两次 Range 请求去读 safetensors 头：
        · 类型指向 checkpoints（Checkpoint / Model 家族：全量 FT 与单挑 unet 都标这个）
        · 类型判不出（folder=None）但文件类型确实是权重（Model / Pruned Model / Diffusion Model / UNet）
        其余一律不嗅探 —— GGUF/.pth/.ckpt 不是 safetensors，读头只会拿到脏字节。"""
        import model_routing
        if os.path.splitext(str(fname or ""))[1].lower() != ".safetensors":
            return False
        if decision.folder == "checkpoints":
            return True
        return (not decision.folder) and str(file_type or "") in model_routing.WEIGHT_FILE_TYPES

    def _sniff_safetensors_header(self, version, f):
        """两段式只读文件头（长度 + 头 JSON）；任何失败返回 None → 降级为「只按类型映射」。

        实测坑：受限/NSFW 版本没权限时下载 307 会跳 auth.civitai.com/login 并回 200 text/html，
        不严格校验状态码与 Content-Type 就会把 HTML 当 safetensors 头解析。"""
        import model_routing
        try:
            url = str(self.api.file_download_url(version, f) or "")
        except Exception:
            return None
        if not url:
            return None
        cap = min(self._SNIFF_MAX_BYTES, model_routing.MAX_HEADER_SIZE)
        deadline = time.monotonic() + self._SNIFF_BUDGET_S
        try:
            return model_routing.probe_header(self._make_header_fetch(url, cap, deadline), max_bytes=cap)
        except Exception:
            return None

    def _make_header_fetch(self, url, cap, deadline):
        """生成 model_routing.probe_header 需要的 fetch(start, end)（HTTP Range 是**闭区间**）。

        校验不过一律返回 None（probe_header 把它当嗅探失败处理，不抛错）：
        - 走 civitai_api.build_opener：307 跳预签名 URL 时必须剥掉 Authorization，
          否则 R2 报签名错（见 _NoAuthRedirect 同一说明）；有 Key 才带 Bearer。
        - 只接受 206：200 说明 Range 被忽略或跳到了登录页，字节偏移对不上，绝不采信。
        - Content-Type 必须是 application/octet-stream：text/html / application/json 都是 C 站限制页。
        - 头 JSON 段（start==8）必须以 `{` 开头。
        - 读满 expect 才算数，且总字节被 cap 夹住、请求带超时。
        - 超过 deadline（_SNIFF_BUDGET_S）直接放弃：同步入队链路不能被嗅探拖住。
        """
        import urllib.request

        def fetch(start, end):
            try:
                if end < start or end + 1 > cap or end - start + 1 > cap:
                    return None
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                headers = {"User-Agent": "Mozilla/5.0 (CivitaiFreeTool)",
                           "Range": "bytes=%d-%d" % (start, end)}
                key = str(self.cfg.get("api_key") or "").strip()
                if key:
                    headers["Authorization"] = "Bearer " + key
                req = urllib.request.Request(url, headers=headers)
                opener = civitai_api.build_opener(
                    self.cfg.get("proxy_address") if self.cfg.get("proxy_enabled") else None,
                    self.cfg.get("ssl_verify", True))
                expect = end - start + 1
                with opener.open(req, timeout=min(self._SNIFF_TIMEOUT_S, max(1.0, left))) as resp:
                    status = getattr(resp, "status", None) or resp.getcode()
                    if status != 206:
                        return None
                    if "octet-stream" not in (resp.headers.get("Content-Type") or "").lower():
                        return None
                    data = b""
                    while len(data) < expect:
                        chunk = resp.read(min(expect - len(data), 64 * 1024))
                        if not chunk:
                            break
                        data += chunk
                    if len(data) != expect:
                        return None
                    if start == 8 and not data.startswith(b"{"):
                        return None
                    return data
            except Exception:
                return None
        return fetch

    def _download_filename(self, version, f, model_obj=None):
        """入队与预检共用的文件名决策；返回 (filename, base_name, src_ext)。"""
        model_name = (model_obj or {}).get("name") or ""
        filename = model_naming.download_name(
            self.cfg, f, model_name, version.get("name", ""),
            multi=len(self._downloadable_variants(version)) > 1)
        base_name, src_ext = os.path.splitext(filename)
        if (self.cfg.get("download_name_mode", "original") == "original"
                and self._variant_suffix(version, f)):
            suffix = model_manager.sanitize_filename(version.get("name", "")) if version.get("name") else ""
            if (self.cfg.get("filename_include_version") and suffix
                    and base_name.endswith("-" + suffix)):
                base_name = base_name[:-(len(suffix) + 1)]
            base_name = model_naming.append_version(
                base_name + self._variant_suffix(version, f), suffix,
                self.cfg.get("filename_include_version"))
        return base_name + src_ext, base_name, src_ext

    @staticmethod
    def _paid_access_info(version, model_obj=None):
        """付费/未解锁判定：公开页不代表文件可下，真实信号在 paidAccess / hasActivePaidAccess。

        返回 {paid, kind, deadline, msg, name} 或 None。deadline 是 epoch 秒（拿不到就给 0，前端不猜
        天数）；kind 供 model_dispositions 留痕（paid_permanent / early_access / unavailable）。
        """
        v = version or {}
        m = model_obj or {}
        paid = v.get("paidAccess") or {}
        avail = str(v.get("availability") or m.get("availability") or "")
        # 模型级 hasActivePaidAccess 只对最新版生效：老版本可能早已免费，
        # 拿模型级信号一刀切会把可下的旧版也拦掉。最新版按发布时间判定（与 related_models 一致），
        # 接口返回顺序不保证按时间倒序（同批发布的版本可能把免费版排在前面）。
        versions = [v for v in (m.get("modelVersions") or []) if isinstance(v, dict)]
        latest = related_models._latest_version(versions) if versions else None
        latest_id = latest.get("id") if latest else None
        model_paid = (m.get("hasActivePaidAccess") is True
                      and (latest_id is None or v.get("id") is None
                           or str(latest_id) == str(v.get("id"))))
        if not (avail in ("EarlyAccess", "Unavailable") or paid or model_paid):
            return None
        deadline = (v.get("earlyAccessDeadline") or v.get("earlyAccessEndsAt")
                    or paid.get("endsAt") or 0)
        ts = 0
        if deadline:
            try:
                import datetime as _dt
                ts = int(_dt.datetime.fromisoformat(
                    str(deadline).replace("Z", "+00:00")).timestamp())
            except (TypeError, ValueError):
                ts = 0
        if paid.get("permanent") or (not paid and model_paid):
            msg, kind = "需付费（永久买断，未解锁）", "paid_permanent"
        elif paid or avail == "EarlyAccess":
            msg, kind = "需付费（Early Access，未解锁）", "early_access"
        else:
            msg, kind = "模型当前不可下载（Unavailable）", "unavailable"
        return {"paid": True, "kind": kind, "deadline": ts, "msg": msg,
                "name": str((m.get("name") if isinstance(m, dict) else "") or v.get("name") or "")}

    @requires_civitai_key("dict")
    def _enqueue_one(self, url, dest_dir=None, skip_if_exists=False, _version=None, _file=None, _model_id=None, dest_subdir="", allow_route=True, allow_paid=False, _model_obj=None, batch_id="", _task_id=None, start=True):
        """同步解析单条 URL 并入队。返回 item dict：{url, ok, msg, task_id?}

        dest_subdir 非空时落盘到归档根下该子目录（逃逸校验复用 _safe_archive_path），为空保持下载目录。
        dest_dir 非空时表示「指定落点」（更新下载：新版直接下到旧版所在文件夹，且不被全局目标搬走）。
        skip_if_exists=True 时做防重复：目标文件已存在、或该版本已在队列里 → 直接跳过不重复下载。
        allow_route=False 时**禁止按类型分流**：只给「收不住 bundle 令牌」的老扩展用（桥入口按
        caps 决定）。桌面自身的下载入口一律保持默认 True。
        allow_paid=True 是手动放行（「仍要下载」/自动化显式指定）：默认付费/未解锁模型不入队，
        因为下载端点只会回 403，重试没有意义，也不该占任务表。
        """
        api = self.api
        u = (url or "").strip()
        item = {"url": u, "ok": False, "msg": ""}
        try:
            model_id, version_id = api.resolve_url(u)
            if _version is not None:
                model_id, version_id = _model_id, _version["id"]
            if not version_id:
                m = api.get_model(model_id)
                vs = m.get("modelVersions") or []
                if not vs:
                    item["msg"] = "模型没有可用版本"
                    return item
                version_id = vs[0]["id"]
            version = _version if _version is not None else api.get_model_version(version_id)
            # 下载链接（/api/download/models/<vid>?fileId=...）解析不出 modelId，但版本载荷自带
            # modelId。不补这一步，归档链路（扩展提交的是 downloadUrl）就永远拿不到 model.type，
            # 类型分流必然判成「判不出」而落回 dest_subdir —— 实测复现过。
            if not model_id:
                mid = version.get("modelId")
                if isinstance(mid, (int, str)) and str(mid).strip().isdigit():
                    model_id = str(mid).strip()
            if not allow_paid:
                if _model_obj is None and model_id:
                    try:
                        _model_obj = api.get_model(model_id)
                    except civitai_api.CivitaiError:
                        pass
                paid = self._paid_access_info(version, _model_obj)
                if paid:
                    return {**item, "ok": False, "model_id": model_id,
                            "version_id": version_id, **paid}
            if _model_obj is None and model_id and _file is None:
                try:
                    _model_obj = api.get_model(model_id)
                except civitai_api.CivitaiError:
                    pass
            if _file is None:
                from urllib.parse import urlsplit, parse_qs
                query = parse_qs(urlsplit(u).query, keep_blank_values=True)
                explicit = [v for k, values in query.items() if k.lower() == 'fileid' for v in values]
                if explicit:
                    if len(set(explicit)) != 1 or not explicit[0].isdigit():
                        raise civitai_api.CivitaiError('下载链接的文件 ID 无效，未退回下载主文件')
                    # 已点名的文件按扩展名判（Civitai 会把真权重标成 type=Other），未点名的仍走附件过滤
                    files = api.model_files(version, explicit_file_id=explicit[0])
                else:
                    is_workflow = (related_models.is_workflow_model(_model_obj)
                                   and self.cfg.get("workflow_download_enabled", True))
                    files = api.workflow_files(version) if is_workflow else self._choose_model_files(version)
                if not files:
                    return {**item, "cancelled": True, "msg": "已取消文件下载"}
                if len(files) > 1:
                    probe = (dest_dir or self._download_target_state()[0]
                             or self._route_probe_dir(_model_obj, version, files[0])
                             or self.cfg.get("download_dir") or "")
                    blockers, warnings = self._download_batch_space_check(files, probe)
                    if blockers:
                        return {**item, "ok": False, "msg": "；".join(blockers),
                                "blockers": blockers, "warnings": warnings}
                    if warnings:
                        item["warnings"] = warnings
                results = [self._enqueue_one(u, dest_dir, skip_if_exists, version, file, model_id,
                                             dest_subdir=dest_subdir, allow_route=allow_route,
                                             allow_paid=allow_paid, _model_obj=_model_obj)
                           for file in files]
                if len(results) == 1: return results[0]
                out = {**item, "ok": any(r.get("ok") for r in results), "items": results,
                        "task_ids": [r["task_id"] for r in results if r.get("task_id")],
                        "msg": "；".join(r.get("msg", "") for r in results)}
                # 归档桥的响应只有一条通道：多文件版本（multi_file_download=all）各文件可能被判进
                # 不同类型目录，但一次响应只能带一个令牌 → 取「真的分流出落点」的那个子任务，
                # 附属文件跟着它走。其余文件的目录各自落各自的（一处对不齐就在扩展侧留痕，见汇报）。
                lead = next((r for r in results if r.get("bundle")), None) \
                    or next((r for r in results if r.get("dest_dir")), None) \
                    or next((r for r in results if r.get("ok")), None) or {}
                for key in ("bundle", "dest_dir", "routed", "route_reason", "route_source"):
                    if lead.get(key) not in (None, "", False):
                        out[key] = lead[key]
                return out
            f = _file if _file is not None else api.pick_file(version)[0]
            hashes = f.get("hashes") or {}
            model_obj = _model_obj
            model_name = (model_obj or {}).get("name") or ""
            if model_id and model_obj is None:
                try:
                    model_obj = api.get_model(model_id)
                    model_name = model_obj.get("name") or ""
                except civitai_api.CivitaiError:
                    pass
            filename, base_name, src_ext = self._download_filename(version, f, model_obj)
            selected_version = dict(version, files=[dict(f, primary=True)] + [dict(other, primary=False) for other in version.get("files", []) if other is not f])
            info = {"fileId": f.get("id"), "source": "civitai", "model_name": model_name or base_name,
                    "modelName": model_name, "versionName": version.get("name", ""),
                    "baseModel": version.get("baseModel") or ""}
            if batch_id:
                info["batch_id"] = str(batch_id)[:80]
            if model_id:
                info["model_id"] = model_id
                info["url"] = "https://%s/models/%s" % ((self.cfg.get("site_domain") or "civitai.red"), model_id)
            if version_id:
                info["version_id"] = version_id
            # 构建 meta（info + sd 元数据）→ 下载完成后自动生成 json 与封面缩略图
            sd_d = (self.cfg.get("site_domain", "civitai.red") or "civitai.red").strip("/")
            site_base = sd_d if "://" in sd_d else "https://" + sd_d
            meta = {}
            try:
                meta = {
                    "info": reverse_parse.build_info(model_obj, selected_version, site_base),
                    "sd": reverse_parse.build_sd_metadata(model_obj, selected_version, site_base),
                }
            except Exception:
                pass
            info["meta"] = meta
            dest_dir = (dest_dir or "").strip()   # 空 = 下载开始时才解析落地目录（入队后再换文件夹也生效）
            subdir = (dest_subdir or "").strip()
            if (not dest_dir and not subdir and related_models.is_workflow_model(model_obj)
                    and self.cfg.get("workflow_download_enabled", True)):
                dest_dir = self._workflow_dest_dir()
            if dest_dir:
                info["dest_explicit"] = True      # 指定落点的（更新下载）不被全局目标/自动归位搬走
                try:
                    os.makedirs(dest_dir, exist_ok=True)
                except Exception:
                    pass
            elif subdir and not allow_route:
                # 归档桥指定子目录（老扩展/未声明 bundle 能力）：落盘到归档根下该子目录
                # （逃逸校验复用 _safe_archive_path）—— 这条就是历史行为，逐字不变
                dest_dir = self._safe_archive_path(self._archive_root(), subdir)
                info["dest_explicit"] = True      # 同样标记，不被全局目标/自动归位搬走
            target, target_err = self._download_target_state()
            if target_err and not dest_dir and not subdir:
                item["msg"] = target_err + "；请重新选择或清空下载目标文件夹"
                return item
            # —— 落点优先级：显式指定（更新下载/归档子目录）> 有效全局目标 > 按类型分流 > 默认 ——
            # 归档子目录排到分流之后，是给「声明了 bundle 能力」的新扩展让路：它带 dest_subdir 只是
            # 归档目录名，真正的落点由分流决定、靠令牌回传；判不出分流时才用 dest_subdir（老行为）。
            bundle_token = ""
            if info.get("dest_explicit"):
                info["route_reason"] = "指定落点优先（更新下载/归档子目录），未分流"
                info["route_source"] = "none"
            elif not allow_route:
                # 能力协商门限：对面的扩展写不了 bundle 形态，分流就等于把本体和归档拆成两处
                info["route_reason"] = ("未分流：扩展未声明 bundle 能力"
                                        "（老扩展的附属文件只会写回归档根，分流会让两者分家；"
                                        "更新浏览器扩展后即可按类型分流）")
                info["route_source"] = "none"
            else:
                routed, route_reason, route_source = self._route_dest_dir(model_obj, version, f, base_name)
                info["route_reason"] = route_reason
                info["route_source"] = route_source
                if routed:
                    # 令牌 = 「这个目录是桌面自己算出来的落点」的凭据，随本次响应回给扩展，
                    # 后续封面/配图/提示词/example.json/评论都用它写进同一个目录。
                    # 只放进 item、不进 task.info：info 会持久化到 download_tasks.json，
                    # 一个 30 分钟就作废的一次性凭据没理由跟着任务历史一起落盘。
                    # 分流与令牌必须成对出现：发不出令牌就当场收回分流决定，本体留在原落盘逻辑里，
                    # 也绝不出现「本体进 ComfyUI、附属文件回归档根」的分家现场。
                    token = ""
                    try:
                        token = browser_bridge.register_bundle(routed)
                    except Exception as e:
                        try:
                            self.log_error("route", "落点令牌登记异常（本次不分流）: %s" % e)
                        except Exception:
                            pass
                    if token:
                        info["routed_dir"] = routed    # 绝对落点；downloader._resolve_dest 认它，压过全局目标
                        bundle_token = token
                    else:
                        info["route_reason"] = ("未分流：落点令牌登记失败"
                                                "（保持现有落盘，避免模型本体与附属文件分家）")
                        info["route_source"] = "none"
            # 分流没成立（或压根没判）时，归档桥的 dest_subdir 才当落点用（与改动前一致）
            if subdir and not dest_dir and not info.get("routed_dir"):
                dest_dir = self._safe_archive_path(self._archive_root(), subdir)
                info["dest_explicit"] = True
            dl_url = api.file_download_url(version, f)
            if not dl_url:
                item["msg"] = "无下载链接"
                return item
            # ★ 全入口查重：目标文件、队列、下载历史、模型库、内容哈希索引任一命中都跳过。
            # 不用 URL 判（签名链接每次都变）；命中时绝不建任务、不写 .part，也绝不覆盖。
            fname = base_name + src_ext
            tdir = (dest_dir or info.get("routed_dir")
                    or self._download_target_state()[0]
                    or self.cfg.get("download_dir") or "").strip()
            dup = self._download_duplicate(version_id, f.get("id"), hashes.get("SHA256"), fname, tdir)
            if dup:
                item.update({"msg": self._download_duplicate_msg(dup), "skipped": True,
                             "dest_dir": dup.get("path") or tdir})
                return item
            size_bytes, size_known = self._preflight_file_size(f)
            blockers, warnings = self._download_placement_check(
                tdir, fname, size_bytes, size_known)
            if blockers:
                item.update({"ok": False, "msg": "；".join(blockers),
                             "blockers": blockers, "warnings": warnings,
                             "dest_dir": tdir})
                return item
            if warnings:
                item["warnings"] = warnings
            task = downloader.DownloadTask(
                url=dl_url, dest_dir=dest_dir, filename=base_name + src_ext,
                expected_sha256=hashes.get("SHA256") or "", info=info)
            if _task_id:
                # 历史重试复用原记录 ID：失败行在任务重新活跃时自动从历史隐藏，
                # 完成/再次失败会覆盖同一条记录，不会留下“旧失败 + 新任务”两份。
                task.id = str(_task_id)
            if size_known and size_bytes:
                task.total = int(size_bytes)
            self._prefetch_task_cover(task)
            if start:
                self.dl.add_task(task)
            else:
                try:
                    self.dl.add_task(task, start=False)
                except TypeError:
                    self.dl.add_task(task)
                    pause = getattr(self.dl, "pause_task", None)
                    if callable(pause):
                        pause(task)
            ok_msg = "已加入队列: %s" % (base_name + src_ext)
            if warnings:
                ok_msg += "（注意：%s）" % "；".join(warnings[:2])
            item.update({"ok": True, "msg": ok_msg, "task_id": task.id})
            # 落点信息给下载列表展示（前端字段由后续任务接；这里保证后端齐全）：
            # dest_dir = 已确定的绝对落点（分流成功或显式指定），空 = 下载开始那一刻才解析全局目标
            item["dest_dir"] = info.get("routed_dir") or dest_dir
            item["route_reason"] = info.get("route_reason", "")
            item["route_source"] = info.get("route_source", "")
            # 归档桥要按这两个字段决定附属文件的写入形态：
            #   routed=True + bundle → {bundle, filename} 令牌形态，附属文件跟着本体进分流目录
            #   没有 bundle           → 老的 {rel_path, data_b64} 形态，dest_subdir 落点就是本体落点
            item["routed"] = bool(info.get("routed_dir"))
            if bundle_token:
                item["bundle"] = bundle_token
        except civitai_api.CivitaiError as e:
            item["msg"] = _friendly_api_error(str(e))[:300]
        except Exception as e:
            item["msg"] = str(e)[:200]
        return item

    def _ensure_enqueue_runtime(self):
        # 测试/旧调用方可能用 Api.__new__ 绕过 __init__：队列按需补齐。
        if getattr(self, "_enqueue_queue", None) is None:
            self._enqueue_queue = queue.Queue(maxsize=2000)
            self._enqueue_workers = []
            self._enqueue_lock = threading.Lock()
            self._batch_last = {}

    def _ensure_enqueue_workers(self):
        self._ensure_enqueue_runtime()
        with self._enqueue_lock:
            if self._enqueue_workers:
                return
            worker = threading.Thread(target=self._enqueue_worker, daemon=True,
                                      name="cft-enqueue")
            worker.start()
            self._enqueue_workers.append(worker)

    def _enqueue_worker(self):
        while True:
            job = self._enqueue_queue.get()
            try:
                if job is None:
                    return
                url, dest_subdir, allow_route, allow_paid, state, batch_id, min_interval = job
                if batch_id and min_interval:
                    self._batch_wait(batch_id, min_interval)
                try:
                    kwargs = {"dest_subdir": dest_subdir, "allow_route": allow_route}
                    if allow_paid:
                        kwargs["allow_paid"] = True
                    if batch_id:
                        kwargs["batch_id"] = batch_id
                    item = self._enqueue_one(url, **kwargs)
                except Exception as e:
                    item = {"url": url, "ok": False, "msg": str(e)[:200]}
                state["items"].append(item)
                state["done"] += 1
                state["finished"] = True
                state["running"] = False
                if batch_id:
                    try:
                        download_batches.record(self._download_batches_path(), batch_id, item)
                    except Exception:
                        pass
                if item.get("paid"):
                    self._note_paid_skipped(url, item)
                elif not item.get("ok") and not item.get("cancelled"):
                    self.log_error("download_submit", "入队失败：%s | %s" % (
                        str(item.get("msg") or "未知原因")[:200], str(url)[:200]))
            finally:
                self._enqueue_queue.task_done()

    def _note_paid_skipped(self, url, item):
        """付费模型被入队闸拦下的记录：不进任务表，但要在诊断里看得到。

        同时把处置写进 model_dispositions.json（持久、扩展「¥ 永久买断」标识的数据源）：
        永久买断双写 v:/m: 两键（C 站按模型购买）；EA 是版本级的只写 v: 键。写失败不影响入队流程。
        """
        rows = getattr(self, "_paid_skipped", None)
        if rows is None:
            rows = self._paid_skipped = []
        rows.append({"url": str(url or "")[:300],
                     "model_id": str(item.get("model_id") or ""),
                     "version_id": str(item.get("version_id") or ""),
                     "msg": str(item.get("msg") or "")[:120],
                     "deadline": int(item.get("deadline") or 0),
                     "at": time.time()})
        del rows[:-100]
        kind = str(item.get("kind") or "")
        if kind not in model_dispositions.KINDS:
            return
        try:
            mid, vid = str(item.get("model_id") or ""), str(item.get("version_id") or "")
            model_dispositions.record(vid, mid, name=item.get("name"), kind=kind,
                                      deadline=item.get("deadline"), url=url)
            if kind == "paid_permanent" and mid.isdigit() and vid.isdigit():
                model_dispositions.record("", mid, name=item.get("name"), kind=kind,
                                          deadline=item.get("deadline"), url=url)
        except Exception:
            pass

    def download_queue_stats(self):
        self._ensure_enqueue_runtime()
        dl = getattr(self, "dl", None)
        try:
            task_bytes = os.path.getsize(config.TASKS_PATH)
        except OSError:
            task_bytes = 0
        workers = [w for w in getattr(dl, "_workers", []) or [] if w.is_alive()]
        persist_event = getattr(dl, "_persist_event", None)
        last_persist = float(getattr(dl, "_last_persist", 0) or 0)
        stats = {
            "enqueue_depth": self._enqueue_queue.qsize(),
            "enqueue_workers": len([w for w in self._enqueue_workers if w.is_alive()]),
            "download_workers": len(workers),
            "active_downloads": len(getattr(dl, "_active_ids", ()) or ()),
            "thread_count": threading.active_count(),
            "task_file_bytes": task_bytes,
            "persist_dirty": bool(persist_event.is_set()) if persist_event is not None else False,
            "persist_age_s": round(time.monotonic() - last_persist, 1) if last_persist else None,
            "persistence_error": str(getattr(dl, "persistence_error", "") or ""),
        }
        if dl is not None:
            try:
                stats.update({
                    "max_files": dl._max_active_downloads(),
                    "connections_per_file": dl._connections_per_file(),
                    "connection_limit": dl._connection_limit(),
                    "connections_active": int(getattr(dl, "_conn_active", 0) or 0),
                    "auto_tune": dl.tuning_snapshot(),
                    "paid_skipped": list(getattr(self, "_paid_skipped", []) or [])[-20:],
                })
            except Exception:
                pass
        return stats

    @requires_civitai_key("dict")
    def dl_enqueue_url(self, url, dest_subdir="", allow_route=True, allow_paid=False,
                       batch_id="", min_interval=0):
        """把 URL 投递到有界入队队列（后台逐条解析入队）。

        这里不再每条 URL 起一个线程：扩展列表批量一次几十上百条时，线程会与
        save_tasks 的写锁互相拖死；队列把并发度固定为 1，深度可观测。
        allow_route=False 只给「声明收不住 bundle 令牌」的桥请求用（见 dl_submit_url_from_bridge）；
        桌面自身入口保持默认 True，照常分流。
        allow_paid=True 只给手动「仍要下载」或自动化显式放行用；默认付费模型直接跳过。
        """
        state = {"running": True, "total": 1, "done": 0, "items": [], "finished": False}
        self._parse_state = state
        self._ensure_enqueue_runtime()
        try:
            self._enqueue_queue.put_nowait((url, dest_subdir, allow_route, allow_paid, state,
                                             str(batch_id or ""), float(min_interval or 0)))
        except queue.Full:
            state.update({"running": False, "finished": True,
                          "items": [{"url": url, "ok": False,
                                     "msg": "入队队列已满（2000 条），请等当前批次解析完再提交"}]})
            return {"started": False, "busy": True,
                    "msg": "入队队列已满（2000 条），请等当前批次解析完再提交"}
        self._ensure_enqueue_workers()
        return {"started": True}

    def _download_batches_path(self):
        return os.path.join(config.APP_DIR, "download_batches.json")

    def _batch_wait(self, batch_id, min_interval):
        if not batch_id or not min_interval:
            return
        if not hasattr(self, "_batch_last"):
            self._batch_last = {}
        with self._enqueue_lock:
            now = time.monotonic()
            last = float(self._batch_last.get(batch_id) or 0)
            delay = last + float(min_interval) - now
            if delay > 0:
                time.sleep(min(delay, 30.0))
            self._batch_last[batch_id] = time.monotonic()

    @requires_civitai_key("dict")
    def dl_submit_urls(self, urls, dest_subdir="", allow_paid=False, batch_id="",
                       rate_per_s=None, label=""):
        """批量提交：只做 URL 形状校验与入队，逐条解析仍在后台串行执行。

        批次账本记录每条 URL 的终局（ok/skipped/failed），任务表只记真正建出的任务；
        速率限制按批次生效，避免 127 条连发把 C 站元数据 API 打成 429。
        """
        if not isinstance(urls, list) or not urls:
            return {"ok": False, "msg": "urls 必须是非空数组"}
        clean, rejected, seen = [], [], set()
        for raw in urls:
            url = str(raw or "").strip()
            if not url or url in seen:
                continue
            seen.add(url)
            if not browser_bridge.is_model_url(url):
                rejected.append({"url": url[:300], "reason": "not_model_url"})
                continue
            clean.append(url)
        if not clean:
            return {"ok": False, "msg": "没有有效的 Civitai 模型链接", "rejected": rejected}
        try:
            rate = max(0.2, min(10.0, float(rate_per_s if rate_per_s is not None
                                              else self.cfg.get("download_batch_rate_per_s", 2.0))))
        except (TypeError, ValueError, OverflowError):
            rate = 2.0
        interval = 1.0 / rate
        try:
            batch = download_batches.create(self._download_batches_path(), clean,
                                            batch_id=batch_id, label=label)
        except ValueError as e:
            return {"ok": False, "msg": str(e)}
        queued = []
        for url in batch["urls"]:
            result = self.dl_enqueue_url(url, dest_subdir, allow_paid=allow_paid,
                                         batch_id=batch["id"], min_interval=interval)
            if result.get("started"):
                queued.append(url)
            else:
                try:
                    download_batches.record(self._download_batches_path(), batch["id"],
                                            {"url": url, "ok": False,
                                             "msg": result.get("msg") or "入队失败"})
                except Exception:
                    pass
        return {"ok": bool(queued), "batch_id": batch["id"], "accepted": len(clean),
                "queued": len(queued), "rejected": rejected,
                "batch": download_batches.get(self._download_batches_path(), batch["id"])}

    def download_batch_state(self, batch_id="", limit=500):
        batch = download_batches.get(self._download_batches_path(), batch_id, limit=limit)
        if batch is None:
            return {"ok": False, "msg": "批次不存在", "batch_id": str(batch_id or "")}
        return {"ok": True, "batch": batch}

    @requires_civitai_key("dict")
    def dl_enqueue_url_sync(self, url, dest_subdir="", allow_route=True, allow_paid=False):
        """Legacy synchronous caller (archive bridge passes dest_subdir); extension endpoint uses dl_submit_url to avoid timeout."""
        if allow_paid:
            item = self._enqueue_one(url, dest_subdir=dest_subdir,
                                     allow_route=allow_route, allow_paid=True)
        else:
            item = self._enqueue_one(url, dest_subdir=dest_subdir,
                                     allow_route=allow_route)
        if item.get("ok"): self._notify_ext_download_started()
        return item

    @requires_civitai_key("dict")
    def dl_submit_url(self, url, dest_subdir="", allow_paid=False):
        """Extension bridge acknowledges submission immediately; selection continues in CFT.

        dest_subdir 必须留着：browser_bridge 的 /api/download 一律按 (url, dest_subdir) 两参调用
        本方法（归档桥的 sendModelToSoftware 靠它把模型文件落进 <归档根>/<目录名>/）。
        桥现在注册的是 dl_submit_url_from_bridge（要收 caps 做能力协商）；本方法保持
        「两参 + 立即应答 + 后台入队」的原样，UI 与老测试都按这个约定调用它。
        """
        try: self.api.resolve_url(url)
        except Exception: return {"ok": False, "msg": "不是有效的 Civitai 模型链接"}
        if allow_paid:
            result = self.dl_enqueue_url(url, dest_subdir, allow_paid=True)
        else:
            result = self.dl_enqueue_url(url, dest_subdir)
        if result.get("started"): self._notify_ext_download_started()
        return {"ok": bool(result.get("started")), "started": bool(result.get("started")),
                "msg": result.get("msg") or "已提交解析；付费/未解锁模型会自动跳过，其余请在 CivitaiFreeTool 下载管理查看结果"}

    @requires_civitai_key("dict")
    def dl_submit_url_from_bridge(self, url, dest_subdir="", caps=None, allow_paid=False):
        """browser_bridge /api/download 的入口：能力协商 + 落点令牌回传只发生在这一层。

        门限为什么落在这里（桥入口）而不是 _route_dest_dir 里面：只有桥的这一次请求知道对面
        那个客户端到底收不收得住 bundle 令牌，而「分流」与「发令牌」必须成对出现——
        分流了却发不出令牌 = 本体进 ComfyUI 类型目录、附属文件被老扩展按 destSubdir 写回
        <归档根>/<目录名>，用户看到的正是「模型下完了但归档没了」的分裂现场。

        三条分支：
        · 没声明 caps → 「立即应答 + 后台入队」（老行为逐字不变），并且这次请求不分流。
        · 声明 caps 且带 dest_subdir → 归档流（扩展会把封面/评论写回来）：改成**同步解析**，
          令牌才能随本次响应出去（后台入队就拿不到了）。同步耗时由 _SNIFF_BUDGET_S 整段预算
          夹住，且这条链路的 URL 带 fileId、不会卡在多文件选择弹窗上（扩展 sendModelToSoftware
          的超时是 10s）。
        · 声明 caps 但不带 dest_subdir → 列表批量提交（扩展只发链接，附属文件由桌面自己生成）：
          这里没有令牌可消费，所以保持「立即应答」，别让每条链接都排队等同一次解析/文件选择；
          分流照常允许，本体与桌面生成的附属文件仍然同目录。
        """
        if not browser_bridge.caps_allow_bundle(caps):
            result = self.dl_enqueue_url(url, dest_subdir, allow_route=False,
                                         allow_paid=allow_paid)
            if result.get("started"): self._notify_ext_download_started()
            return {"ok": bool(result.get("started")), "started": bool(result.get("started")),
                    "msg": result.get("msg") or "已提交解析；付费/未解锁模型会自动跳过，其余请在 CivitaiFreeTool 下载管理查看结果"}
        if not (dest_subdir or "").strip():
            result = self.dl_enqueue_url(url, dest_subdir, allow_route=True,
                                         allow_paid=allow_paid)
            if result.get("started"): self._notify_ext_download_started()
            return {"ok": bool(result.get("started")), "started": bool(result.get("started")),
                    "msg": result.get("msg") or "已提交解析；付费/未解锁模型会自动跳过，其余请在 CivitaiFreeTool 下载管理查看结果"}
        try: self.api.resolve_url(url)
        except Exception: return {"ok": False, "msg": "不是有效的 Civitai 模型链接"}
        item = self.dl_enqueue_url_sync(url, dest_subdir, allow_route=True,
                                        allow_paid=allow_paid)
        out = {"ok": bool(item.get("ok")), "started": bool(item.get("ok")),
               "msg": item.get("msg", ""),
               "dest_dir": item.get("dest_dir", ""), "routed": bool(item.get("routed")),
               "route_reason": item.get("route_reason", ""),
               "route_source": item.get("route_source", "")}
        if item.get("bundle"):
            out["bundle"] = item["bundle"]
        if item.get("cancelled") or item.get("skipped"):
            out["cancelled"] = bool(item.get("cancelled"))
            out["skipped"] = bool(item.get("skipped"))
        return out

    @staticmethod
    def _notify_ext_download_started():
        """入队成功后通知前端自动切到「下载管理」页（pywebview evaluate_js，失败静默）"""
        try:
            import webview as _wv
            for w in _wv.windows:
                try:
                    w.evaluate_js("window.__extDownloadStarted && window.__extDownloadStarted()")
                except Exception:
                    pass
        except Exception:
            pass

    # ---------------- 参考图库（/api/reference/*：数据面在 reference_library，这里只做编排） ----------------

    def _reference_root(self):
        """参考图根：config.reference_dir；空 = <APP_DIR>/references（回落同 _archive_root 写法）。"""
        return reference_library.reference_root(self.cfg)

    def _reference_lib(self):
        """懒建索引实例；用户改了 reference_dir 后按根重建（库文件在 APP_DIR，根只管文件落盘）。"""
        root = self._reference_root()
        lib = getattr(self, "_reference_lib_obj", None)
        if lib is None or lib.root != root:
            lib = reference_library.ReferenceLibrary(root=root)
            self._reference_lib_obj = lib
        return lib

    def _reference_fetch_meta(self, image_id):
        """C 站单图元数据（get_image_metadata，withMeta=true）：构造与 get_gallery_metadata 同款
        （10s 超时、代理/站点根同源）。受限图匿名拉不到时 API 返回空 items → 这里返回 {}，
        上层据此走 has_meta=0 / reason:"no_meta"，绝不编造参数。"""
        proxy = self.cfg.get("proxy_address") if self.cfg.get("proxy_enabled") else None
        client = civitai_api.CivitaiAPI(self.cfg.get("api_key", ""), timeout=10, proxy=proxy,
                                        verify=self.cfg.get("ssl_verify", True),
                                        site_base=self.cfg.get("site_domain", ""))
        try:
            return client.get_image_metadata(image_id)
        except Exception:
            return {}

    def _reference_download(self, url, dest):
        """下载原图（proxy/超时/体积闸与 _images_fill_run 同源）；原图超限换显示档重试一次。
        返回 (ok, note)；失败不留半截文件（_download_image_limited 原子替换）。"""
        proxy = self.cfg.get("proxy_address") if self.cfg.get("proxy_enabled") else None
        verify = self.cfg.get("ssl_verify", True)
        deadline_s = _fetch_deadline_s(self.cfg)
        deadline = time.monotonic() + deadline_s
        note = {}
        ok = _download_image_limited(url, dest, timeout=min(60, max(5, deadline_s)), proxy=proxy,
                                     verify=verify, max_bytes=_image_cap_bytes(self.cfg),
                                     deadline=deadline, meta=note)
        if not ok and note.get("reason") == "too_large":
            tier_url = _image_display_fallback(url, self.cfg)
            if tier_url and tier_url != url:
                ok = _download_image_limited(tier_url, dest, timeout=min(60, max(5, deadline_s)),
                                             proxy=proxy, verify=verify,
                                             max_bytes=_image_cap_bytes(self.cfg),
                                             deadline=deadline, meta=note)
        return ok, note

    def reference_save(self, body):
        """POST /api/reference/save 全流程，两个分支二选一（契约 §五 save 行）：

        · imageId 分支（v1.1 契约原语义，一字未动）：解析 imageId → 拉元数据 → 下载原图
          → sidecar → sqlite；
        · localPath 分支（P3 增补）：本地绝对路径直接入库，跳过 fetch_meta 与下载；
          幂等键 = reference_library.local_id_for_path（sha1(绝对路径+mtime+size) → 9e15 段
          正整数，与真实 C 站 id 空间不相交）。localPath 与 imageId 同给时 localPath 优先，
          成功响应带 reason:"local_path_priority" 提示语义。

        幂等：同键已入库直接 already:true（不重复落盘）；并发同键在进程内锁里串行
        （契约 v1.1 第 6 条，锁内首查即「二次 get」）；集合未提供落「未分类」。
        """
        body = body if isinstance(body, dict) else {}
        local_path = str(body.get("localPath") or "").strip()
        image_id = reference_library.parse_image_ref(body.get("imageId"))
        if not local_path and image_id is None:
            return {"ok": False, "reason": "bad_ref"}
        if local_path:
            local_id = reference_library.local_id_for_path(local_path)
            if local_id is None:
                return {"ok": False, "reason": "bad_local_path"}
            with _reference_save_guard(local_id):
                out = self._reference_save_local(body, local_path, local_id)
            if out.get("ok"):
                if image_id is not None:
                    out["reason"] = "local_path_priority"
                elif not out.get("already"):
                    out["reason"] = "no_meta"     # 本地分支恒无 C 站元数据，对齐 no_meta 语义
            return out
        with _reference_save_guard(image_id):
            return self._reference_save_flow(body, image_id)

    def _reference_save_local(self, body, local_path, local_id):
        """localPath 分支主体（调用方已持同 local_id 锁）：PIL 校验 → 复制进库 → sidecar → 登记。

        不拉 C 站元数据不下载：base_family 用「未标注」（本地图没有 baseModel 语义）、
        has_meta=0、prompt/参数留空；来源路径记 sidecar.localPath 与 extra_json 便于溯源。
        集合语义与 imageId 分支一致（未提供落「未分类」）；源文件只复制不移动。
        """
        lib = self._reference_lib()
        existing = lib.get(local_id)
        if existing is not None:
            return {"ok": True, "already": True, "path": existing.get("path") or "",
                    "collection": existing.get("collection_name") or "", "hasMeta": False}
        try:
            from PIL import Image
            with Image.open(local_path) as im:
                im.load()
                width, height = im.size
        except Exception:
            return {"ok": False, "reason": "not_an_image"}
        collection_name = reference_library.sanitize_name(
            body.get("collection"), reference_library.UNFILED_COLLECTION) \
            or reference_library.UNFILED_COLLECTION
        saved_ts = time.time()
        src_ext = os.path.splitext(local_path)[1].lower()
        ext = src_ext if src_ext in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp") else ".jpg"
        rel = reference_library.rel_path_for(
            collection_name, reference_library.UNTAGGED_BASE, time.localtime(saved_ts),
            local_id, reference_library.short_title(""), ext)
        dest = os.path.join(self._reference_root(), rel)
        try:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
        except OSError as e:
            return {"ok": False, "msg": "参考图目录不可写: %s" % str(e)[:120]}
        try:
            shutil.copyfile(local_path, dest)
        except OSError as e:
            try:
                os.remove(dest)                   # 半截文件不留盘（失败必须显式暴露）
            except OSError:
                pass
            return {"ok": False, "msg": "本地图片复制失败: %s" % str(e)[:120]}
        ens = lib.ensure_collection(collection_name)
        collection_name = ens.get("name") or collection_name   # 名字可能被 sanitize 微调
        try:
            sidecar = reference_library.build_sidecar(
                {}, image_id=local_id, url="", collection_name=collection_name,
                saved_at=reference_library.now_stamp(saved_ts))
            sidecar["localPath"] = os.path.abspath(local_path)
            sidecar["width"], sidecar["height"] = width, height
            reference_library.write_sidecar(dest + ".json", sidecar)
        except OSError as e:
            return {"ok": False, "msg": "sidecar 写入失败: %s" % str(e)[:120]}
        reg = lib.register({
            "image_id": local_id, "path": dest, "collection_id": ens.get("id"),
            "base_model": reference_library.UNTAGGED_BASE,
            "checkpoint": None, "loras": [], "prompt": "", "negative": "",
            "width": width, "height": height, "seed": None, "steps": None,
            "cfg": None, "sampler": "", "username": "", "post_id": None,
            "source_url": "", "nsfw": 0, "created_at": None,
            "saved_at": reference_library.now_stamp(saved_ts), "has_meta": 0,
            "extra_json": json.dumps({"localPath": os.path.abspath(local_path)},
                                     ensure_ascii=False),
        })
        if not reg.get("ok"):
            return {"ok": False, "msg": reg.get("msg") or "登记失败"}
        return {"ok": True, "path": dest, "collection": collection_name, "hasMeta": False}

    def _reference_save_flow(self, body, image_id):
        """save 主体（调用方已持同 imageId 锁）：并发下同 id 只会走完一次下载→登记。"""
        lib = self._reference_lib()
        existing = lib.get(image_id)
        if existing is not None:
            return {"ok": True, "already": True, "path": existing.get("path") or "",
                    "collection": existing.get("collection_name") or "",
                    "hasMeta": bool(existing.get("has_meta"))}
        meta = self._reference_fetch_meta(image_id)
        url = str(body.get("originalUrl") or "").strip()
        if not url:
            url = str((meta or {}).get("url") or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            return {"ok": False, "msg": "未提供原图直链，且 C 站未返回可下载地址"}
        collection_name = reference_library.sanitize_name(
            body.get("collection"), reference_library.UNFILED_COLLECTION) \
            or reference_library.UNFILED_COLLECTION
        params = reference_library.extract_params(meta)
        base_family = reference_library.sanitize_name(
            (meta or {}).get("baseModel"), reference_library.UNTAGGED_BASE) \
            or reference_library.UNTAGGED_BASE
        saved_ts = time.time()
        rel = reference_library.rel_path_for(
            collection_name, base_family, time.localtime(saved_ts), image_id,
            reference_library.short_title(params.get("prompt")),
            reference_library.ext_for_url(url))
        dest = os.path.join(self._reference_root(), rel)
        try:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
        except OSError as e:
            return {"ok": False, "msg": "参考图目录不可写: %s" % str(e)[:120]}
        ok, note = self._reference_download(url, dest)
        if not ok:
            # deadline 文案按调用方区分（契约 v1.1 第 4 条）：参考图保存没有补帧那套续扫兜底
            return {"ok": False, "msg": _image_download_note(note, self.cfg,
                                                             deadline_note="保存超时，请重试")}
        has_meta = 1 if reference_library.has_generation_meta(meta) else 0
        ens = lib.ensure_collection(collection_name)
        collection_name = ens.get("name") or collection_name   # 名字可能被 sanitize 微调
        try:
            reference_library.write_sidecar(dest + ".json", reference_library.build_sidecar(
                meta, image_id=image_id, url=url, collection_name=collection_name,
                saved_at=reference_library.now_stamp(saved_ts)))
        except OSError as e:
            return {"ok": False, "msg": "sidecar 写入失败: %s" % str(e)[:120]}
        extra = {"pageUrl": str(body.get("pageUrl") or "")} if body.get("pageUrl") else {}
        reg = lib.register({
            "image_id": image_id, "path": dest, "collection_id": ens.get("id"),
            "base_model": base_family, "checkpoint": params.get("checkpoint"),
            "loras": params.get("loras"), "prompt": params.get("prompt"),
            "negative": params.get("negative"), "width": (meta or {}).get("width"),
            "height": (meta or {}).get("height"), "seed": params.get("seed"),
            "steps": params.get("steps"), "cfg": params.get("cfg"), "sampler": params.get("sampler"),
            "username": (meta or {}).get("username"), "post_id": (meta or {}).get("postId"),
            "source_url": url, "nsfw": reference_library.nsfw_bits(meta),
            "created_at": (meta or {}).get("createdAt"),
            "saved_at": reference_library.now_stamp(saved_ts), "has_meta": has_meta,
            "extra_json": json.dumps(extra, ensure_ascii=False),
        })
        if not reg.get("ok"):
            return {"ok": False, "msg": reg.get("msg") or "登记失败"}
        out = {"ok": True, "path": dest, "collection": collection_name, "hasMeta": bool(has_meta)}
        if not has_meta:
            out["reason"] = "no_meta"
        return out

    def reference_check(self, imageId=""):
        image_id = reference_library.parse_image_ref(imageId)
        if image_id is None:
            return {"ok": False, "reason": "bad_ref"}
        return self._reference_lib().check(image_id)

    def reference_items(self, collection="all", q="", base="", ratio="", starred="",
                        nsfw="show", sort="saved", page=1, page_size=100):
        """GET /api/reference/items：参数就是桥层透传的查询串，筛选/分页全在 reference_library。"""
        return self._reference_lib().items(collection=collection, q=q, base=base, ratio=ratio,
                                           starred=starred, nsfw=nsfw, sort=sort,
                                           page=page, page_size=page_size)

    def reference_collections(self):
        return {"ok": True, "collections": self._reference_lib().collections()}

    def reference_collections_post(self, body):
        body = body if isinstance(body, dict) else {}
        action = str(body.get("action") or "")
        if action == "create":
            return self._reference_lib().collection_create(body.get("name"))
        if action == "rename":
            return self._reference_lib().collection_rename(body.get("id"), body.get("new_name"))
        if action == "delete":
            return self._reference_lib().collection_delete(body.get("id"))
        return {"ok": False, "msg": "action 必须是 create/rename/delete"}

    def reference_update(self, body):
        """POST /api/reference/update：换集合（物理搬文件 + sidecar.collection 同步）与置星。"""
        body = body if isinstance(body, dict) else {}
        image_id = reference_library.parse_image_ref(body.get("imageId"))
        if image_id is None:
            return {"ok": False, "reason": "bad_ref"}
        lib = self._reference_lib()
        path = ""
        if body.get("collection_id") not in (None, ""):
            moved = lib.move_to_collection(image_id, body.get("collection_id"))
            if not moved.get("ok"):
                return moved
            path = moved.get("path") or ""
        if body.get("starred") is not None:
            star = lib.set_star(image_id, body.get("starred"))
            if not star.get("ok"):
                return star
        out = {"ok": True}
        if path:
            out["path"] = path
        return out

    def reference_delete(self, body):
        body = body if isinstance(body, dict) else {}
        image_id = reference_library.parse_image_ref(body.get("imageId"))
        if image_id is None:
            return {"ok": False, "reason": "bad_ref"}
        return self._reference_lib().delete(image_id)

    def reference_thumbnail(self, imageId="", w=""):
        """GET /api/reference/thumbnail：JPEG 字节经 {"body": bytes} 由桥直写（JSON 编不了二进制）。"""
        image_id = reference_library.parse_image_ref(imageId)
        if image_id is None:
            return {"ok": False, "reason": "bad_ref"}
        data = self._reference_lib().thumbnail(image_id, w)
        if not data:
            return {"ok": False, "msg": "参考图不存在或无法解码"}
        return {"ok": True, "body": data, "mime": "image/jpeg"}

    def reference_thumbnail_b64(self, imageId="", w=""):
        """缩略图 data URI（契约 v1.1 第 3 条，窗口模式 b64 备选；前端若走绝对 URL 方案则不消费）。

        与 reference_thumbnail 同一数据面，只是把 JPEG 字节编成 data:image/jpeg;base64,…
        走 JSON 通道：窗口模式（location.protocol 非 http/https）不拼绝对 URL 也能进 <img src>。
        """
        import base64
        image_id = reference_library.parse_image_ref(imageId)
        if image_id is None:
            return {"ok": False, "reason": "bad_ref"}
        data = self._reference_lib().thumbnail(image_id, w)
        if not data:
            return {"ok": False, "msg": "参考图不存在或无法解码"}
        return {"ok": True, "dataUri": "data:image/jpeg;base64,"
                                       + base64.b64encode(data).decode("ascii")}

    # ---------------- 按作者批量导入参考图（作业中心长任务） ----------------
    def reference_import_user_start(self, body):
        """POST /api/reference/import-user：按 C 站作者批量导入参考图。

        body: {author, collection?, nsfw?("all"|"safe"), max_count?}
        返回 {ok, started, job_id, queued, root, free_bytes, username, collection, max_count, nsfw}。
        同一时间只允许一个导入任务（job_scheduler 资源 reference_import 串行排队）。
        """
        body = body if isinstance(body, dict) else {}
        username = reference_import.parse_author_ref(
            body.get("author") or body.get("username") or body.get("url"))
        if not username:
            return {"ok": False, "reason": "bad_author", "msg": "无法识别作者链接或用户名"}
        collection = str(body.get("collection") or "").strip()
        nsfw_mode = str(body.get("nsfw") or "all").strip().lower()
        if nsfw_mode not in reference_import.NSFW_MODES:
            nsfw_mode = "all"
        try:
            max_count = max(0, int(body.get("max_count") or 0))
        except (TypeError, ValueError):
            max_count = 0
        max_count = min(max_count, 200000)
        current = getattr(self, "_reference_import_state", None)
        if isinstance(current, dict) and current.get("running"):
            return {"ok": False, "reason": "busy", "msg": "已有参考图导入任务在运行"}
        root = self._reference_root()
        try:
            os.makedirs(root, exist_ok=True)
            free = int(shutil.disk_usage(root).free)
        except OSError as exc:
            return {"ok": False, "reason": "root_unwritable",
                    "msg": "参考图目录不可写: %s" % str(exc)[:120]}
        if free < reference_import.MIN_FREE_BYTES:
            return {"ok": False, "reason": "low_disk", "free_bytes": free,
                    "msg": "参考图目录所在磁盘剩余空间不足 200MB"}
        collection_name = reference_library.sanitize_name(
            collection, reference_library.UNFILED_COLLECTION) or reference_library.UNFILED_COLLECTION
        state = {"running": True, "job_id": "", "username": username,
                 "collection": collection_name, "nsfw": nsfw_mode, "max_count": max_count,
                 "total": max_count if max_count > 0 else 0, "done": 0, "pages": 0,
                 "scanned": 0, "saved": 0, "skipped": 0, "failed": 0, "no_meta": 0,
                 "processed": 0, "msg": "正在读取作者图片列表…", "error": "",
                 "error_code": "", "cancelled": False, "failures": [], "last_error": "",
                 "result": {}, "root": root, "free_bytes": free}
        self._reference_import_state = state
        cancel = threading.Event()
        self._reference_import_cancel = cancel
        lock = threading.Lock()
        meta = {"username": username, "collection": collection, "nsfw": nsfw_mode,
                "max_count": max_count, "resumable": True,
                "resume_hint": "按上次作者重新扫描；已入库的图片会跳过"}
        job_id, queued, _acquired = self._job_gate_start(
            "reference_import", "reference_import", "参考图导入 · %s" % username,
            state["total"], state, meta)
        state["job_id"] = job_id
        state["queued"] = queued

        def work():
            if job_id and not self._job_gate_wait("reference_import", job_id, state):
                state["running"] = False
                state["cancelled"] = True
                state["msg"] = "已取消排队"
                self._job_gate_finish("reference_import", job_id, "cancelled", state["msg"])
                return
            try:
                client = civitai_api.CivitaiAPI(
                    self.cfg.get("api_key", ""), timeout=30,
                    proxy=self.cfg.get("proxy_address") if self.cfg.get("proxy_enabled") else None,
                    verify=self.cfg.get("ssl_verify", True),
                    site_base=self.cfg.get("site_domain", ""))
                reference_import.import_author(
                    client, self._reference_lib(), root, username,
                    collection=collection, nsfw_mode=nsfw_mode, max_count=max_count,
                    download=self._reference_download, state=state, lock=lock,
                    cancel=cancel,
                    pause_wait=(lambda: self._job_pause_wait(job_id)) if job_id else None,
                    workers=reference_import.DEFAULT_WORKERS)
            except Exception as exc:
                with lock:
                    state["running"] = False
                    state["error"] = str(exc)[:200]
                    state["error_code"] = "internal"
                    state["msg"] = "导入出错"
            finally:
                state["running"] = False
                if job_id:
                    status = ("cancelled" if state.get("cancelled") else
                              "failed" if state.get("error") else "done")
                    self._job_gate_finish("reference_import", job_id, status,
                                          state.get("msg") or "", state.get("error") or "")

        threading.Thread(target=work, daemon=True).start()
        return {"ok": True, "started": True, "job_id": job_id, "queued": queued,
                "root": root, "free_bytes": free, "username": username,
                "collection": collection_name, "max_count": max_count, "nsfw": nsfw_mode}

    def reference_import_user_state(self, jobId=""):
        """GET /api/reference/import-user/state?jobId=：返回当前导入状态与作业快照。"""
        state = getattr(self, "_reference_import_state", None)
        out = {"ok": True,
               "state": reference_import.snapshot(state) if isinstance(state, dict) else None}
        job_id = str(jobId or "").strip()
        store = getattr(self, "job_store", None)
        if not job_id and isinstance(state, dict):
            job_id = str(state.get("job_id") or "").strip()
        if job_id and store is not None:
            job = store.get(job_id)
            if job:
                out["job"] = self._job_snapshot(job)
        return out

    def reference_import_user_cancel(self, body):
        """POST /api/reference/import-user/cancel：请求停止当前导入（当前下载完成后停）。"""
        body = body if isinstance(body, dict) else {}
        job_id = str(body.get("jobId") or body.get("job_id") or "").strip()
        state = getattr(self, "_reference_import_state", None)
        if not isinstance(state, dict) or not state.get("running"):
            return {"ok": False, "msg": "没有正在运行的参考图导入任务"}
        if job_id:
            self.job_cancel(job_id)
        cancel = getattr(self, "_reference_import_cancel", None)
        if cancel is not None:
            cancel.set()
        return {"ok": True, "msg": "已请求停止；当前下载完成后停止"}

    # ---------------- 归档桥（Chrome 扩展归档助手用） ----------------
    def archive_config(self):
        """归档配置：archive_root 未设置时回落 download_dir"""
        return {"archive_root": self.cfg.get("archive_root") or self.cfg.get("download_dir") or "",
                "download_dir": self.cfg.get("download_dir") or ""}

    # ---------------- 单图归档（扩展 SAVE 徽章保存的图片资源） ----------------
    _ARCHIVE_IMAGE_EXTS = frozenset((
        "jpg", "jpeg", "png", "webp", "gif", "bmp", "avif",
        "mp4", "webm", "mov", "m4v",
    ))
    _ARCHIVE_VIDEO_EXTS = frozenset(("mp4", "webm", "mov", "m4v"))

    def _archive_images_dir(self):
        """单图归档目录：<archive_root 或 download_dir>/Images；未配置返回空串。"""
        try:
            return os.path.join(self._archive_root(), "Images")
        except Exception:
            return ""

    @staticmethod
    def _archive_sidecar_meta(media_path):
        """读取单图同名 JSON 的展示字段；兼容新包装与旧版原始图片对象。"""
        out = {"has_meta": False, "prompt": "", "base_model": "", "username": "",
               "width": 0, "height": 0, "model_id": "", "version_id": ""}
        sidecar = os.path.splitext(media_path)[0] + ".json"
        try:
            if not os.path.isfile(sidecar) or os.path.getsize(sidecar) > 2 * 1024 * 1024:
                return out
            with open(sidecar, encoding="utf-8-sig") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                return out
            inner = data.get("meta") if isinstance(data.get("meta"), dict) else {}
            gen = inner.get("meta") if isinstance(inner.get("meta"), dict) else inner
            gen = gen if isinstance(gen, dict) else {}
            out["has_meta"] = bool(gen)
            out["prompt"] = str(gen.get("prompt") or "")[:600]
            out["base_model"] = str(data.get("baseModel") or gen.get("baseModel") or "")[:120]
            out["username"] = str(data.get("username") or "")[:120]
            try:
                out["width"] = int(data.get("width") or gen.get("width") or 0)
                out["height"] = int(data.get("height") or gen.get("height") or 0)
            except (TypeError, ValueError):
                out["width"] = out["height"] = 0
            out["model_id"] = str(data.get("modelId") or "")[:32]
            out["version_id"] = str(data.get("versionId") or "")[:32]
        except Exception:
            pass
        return out

    def archive_images_list(self, q="", limit=500):
        """列出扩展 SAVE 保存的图片/视频及其生成数据摘要，按落盘时间倒序。"""
        folder = self._archive_images_dir()
        if not folder:
            return {"ok": True, "configured": False, "exists": False, "dir": "",
                    "items": [], "total": 0, "truncated": False}
        directory = os.path.abspath(folder)
        if not os.path.isdir(directory):
            return {"ok": True, "configured": True, "exists": False, "dir": directory,
                    "items": [], "total": 0, "truncated": False}
        try:
            limit = max(1, min(1000, int(limit or 500)))
        except (TypeError, ValueError):
            limit = 500
        needle = str(q or "").strip().lower()
        ledger = {}
        try:
            ledger_file = os.path.join(config.APP_DIR, "tab_cleanup.json")
            ledger = tab_cleanup.load(ledger_file).get("ledger") or {}
        except Exception:
            ledger = {}
        try:
            entries = list(os.scandir(directory))
        except OSError as exc:
            return {"ok": False, "configured": True, "exists": True, "dir": directory,
                    "items": [], "total": 0, "truncated": False, "msg": str(exc)[:160]}
        items = []
        for entry in entries:
            try:
                if not entry.is_file(follow_symlinks=False):
                    continue
                ext = os.path.splitext(entry.name)[1].lower().lstrip(".")
                if ext not in self._ARCHIVE_IMAGE_EXTS:
                    continue
                path = os.path.abspath(entry.path)
                st = entry.stat(follow_symlinks=False)
                stem = os.path.splitext(entry.name)[0]
                match = re.search(r"_(\d+)$", stem)
                image_id = match.group(1) if match else ""
                meta = self._archive_sidecar_meta(path)
                led = ledger.get(("image:" + image_id) if image_id else "") or {}
                if not image_id and led:
                    image_id = str(led.get("id") or "")
                title = str(led.get("title") or "").strip()
                page_url = str(led.get("url") or "").strip()
                if not title:
                    title = meta["base_model"] or meta["username"] or ""
                haystack = " ".join((
                    entry.name, title, meta["prompt"], image_id,
                    meta["base_model"], meta["username"], meta["model_id"],
                )).lower()
                if needle and needle not in haystack:
                    continue
                try:
                    url_local = pathlib.Path(path).as_uri()
                except Exception:
                    url_local = ""
                if not page_url and image_id:
                    site = str(self.cfg.get("site_domain") or "civitai.com").strip()
                    if "://" not in site:
                        site = "https://" + site
                    page_url = site.rstrip("/") + "/images/" + image_id
                items.append({
                    "id": image_id,
                    "name": entry.name,
                    "path": path,
                    "ext": ext,
                    "kind": "video" if ext in self._ARCHIVE_VIDEO_EXTS else "image",
                    "bytes": int(st.st_size or 0),
                    "saved_at": int(st.st_mtime or 0),
                    "title": title[:200],
                    "prompt": meta["prompt"],
                    "has_meta": meta["has_meta"],
                    "base_model": meta["base_model"],
                    "username": meta["username"],
                    "width": meta["width"],
                    "height": meta["height"],
                    "model_id": meta["model_id"],
                    "version_id": meta["version_id"],
                    "page_url": page_url,
                    "url_local": url_local,
                    "url_http": "/api/media?p=" + urllib.parse.quote(path, safe=""),
                })
            except Exception:
                continue
        items.sort(key=lambda item: (item["saved_at"], item["name"].lower()), reverse=True)
        total = len(items)
        return {"ok": True, "configured": True, "exists": True, "dir": directory,
                "items": items[:limit], "total": total, "truncated": total > limit}

    def archive_images_open_dir(self):
        """确保单图归档目录存在并在系统文件管理器中打开。"""
        folder = self._archive_images_dir()
        if not folder:
            return {"ok": False, "code": "not_configured", "msg": "归档根目录未设置"}
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as exc:
            return {"ok": False, "msg": str(exc)[:160]}
        result = self.open_in_folder(folder)
        if isinstance(result, dict):
            out = dict(result)
            out["path"] = os.path.abspath(folder)
            return out
        return {"ok": bool(result), "path": os.path.abspath(folder)}

    # —— 浏览器扩展状态（权威副本在桌面，扩展侧只是缓存；docs/ext-state-contract.md）——

    def _ext_state_roots(self):
        """旧镜像所在的候选根：归档根（含 download_dir 回落）+ 下载目录，去重保序。"""
        roots = []
        for raw in (self.cfg.get("archive_root"), self.cfg.get("download_dir")):
            text = str(raw or "").strip()
            if text and text not in roots:
                roots.append(text)
        return roots

    def ext_config_get(self):
        return {"ok": True, "source": "desktop", "app_version": APP_VERSION,
                "config": ext_state.get_config(self.cfg)}

    def ext_config_patch(self, patch):
        saved, clean, warnings = ext_state.patch_config(self.cfg, patch)
        if not saved:
            return {"ok": False, "msg": "扩展配置写入失败", "config": clean, "warnings": warnings}
        return {"ok": True, "config": clean, "warnings": warnings}

    def ext_history_append(self, records):
        return ext_state.append_records(records, roots=self._ext_state_roots())

    def ext_history_get(self, limit=500):
        return ext_state.get_history(limit, roots=self._ext_state_roots())

    def _archive_root(self):
        """归档根目录（回落下载目录）；为空抛 ValueError"""
        root = (self.cfg.get("archive_root") or self.cfg.get("download_dir") or "").strip()
        if not root:
            raise ValueError("归档根目录未设置")
        return root

    @staticmethod
    def _safe_archive_path(root, rel_path):
        """rel_path 安全校验：拒绝 .. 逃逸/绝对路径/盘符，返回落盘完整路径

        单根便捷入口（老调用方与测试都按这个签名用）；多根版本见 _safe_path_in_roots。
        """
        return Api._safe_path_in_roots([root], rel_path)

    @staticmethod
    def _safe_path_in_roots(roots, rel_path):
        """rel_path 在「任一允许根」内的安全落点：全部不命中就抛 ValueError（同 _safe_archive_path 口径）

        形状校验（空/盘符/绝对/UNC）在循环外做一次，保证每个根用同一套标准；
        逐根做 containment：落点必须严格在该根内（等于根自身也拒——归档不能直接往根里写文件）。
        为什么要多根版本：分流后的落点在 ComfyUI 目录下、归档根之外，只认归档根会一律被拒。
        """
        rel = (rel_path or "").strip()
        if not rel:
            raise ValueError("rel_path 不能为空")
        # 盘符（C:）/绝对路径/UNC 拦截（Windows 逃逸面），无新依赖
        if (len(rel) >= 2 and rel[1] == ":") or rel.startswith(("\\\\", "/", "\\")):
            raise ValueError("非法路径")
        normed = []
        for root in (roots or ()):
            rn = path_util.norm_root(root)
            if rn:
                normed.append(rn)
        if not normed:
            raise ValueError("非法路径")
        for rn in normed:
            full = os.path.normpath(os.path.join(rn, rel))
            full_n = path_util.norm_root(full)
            if not full_n:
                continue
            if path_util.is_within(rn, full_n) and full_n != rn:
                return full
        raise ValueError("非法路径：禁止逃逸归档根目录")

    def _archive_allowed_roots(self):
        """归档写入的允许根（规范化去重）：归档根 + _models_roots()。

        _models_roots() 已经包含 models_dirs，并且只在 route_by_type 开启且目录有效时并入
        comfyui_models_root —— 令牌目录本来就只有「分流开着」才会发出来，所以这里直接复用，
        不再自己判一次开关（两处判定早晚会分叉）。
        """
        roots = []
        try:
            roots.append(self._archive_root())
        except Exception:
            pass          # 归档根没配置也不影响令牌目录这一侧的校验
        try:
            roots.extend(self._models_roots() or [])
        except Exception:
            pass
        out, seen = [], set()
        for r in roots:
            n = path_util.norm_root(r)
            if n and n not in seen:
                seen.add(n)
                out.append(n)
        return out

    def archive_write(self, rel_path, data, target_dir=""):
        """归档写盘：二进制写入并返回完整路径

        两种形态（对应 /api/archive/file 的两个请求体）：
        · target_dir 为空 → rel_path 相对归档根，历史行为逐字不变
        · target_dir 非空 → 桥层由 bundle 令牌解析出的**绝对目录**，文件名就是 rel_path 位上的
          纯基名；这里再复核一遍「目录仍在允许根内 + 名字是纯基名」才写。令牌只证明
          「这个目录是桌面自己算出来的落点」，不证明它今天还合法（用户可能中途改了设置）。
        """
        if target_dir:
            return self._archive_write_bundle(str(target_dir), rel_path, data)
        root = self._archive_root()
        full = self._safe_archive_path(root, rel_path)
        parent = os.path.dirname(full)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(full, "wb") as f:
            f.write(data or b"")
        return full

    def _archive_write_bundle(self, target_dir, filename, data):
        """bundle 形态写盘：令牌目录（绝对）+ 纯基名 → 复核后落盘，非法一律 ValueError（桥回 400）"""
        import model_routing
        d = path_util.norm_root(target_dir)
        if not d:
            raise ValueError("落点目录为空")
        roots = self._archive_allowed_roots()
        if not any(path_util.is_within(r, d) for r in roots):
            raise ValueError("非法路径：落点目录不在允许的归档根/模型根内")
        if not os.path.isdir(d):
            raise ValueError("落点目录已不存在")
        try:
            # 令牌目录本身是被人在盘上换成链接/junction 时绝不跟（分流目录是我们在入队时建的，
            # 但 30 分钟 TTL 内用户什么都可能做）
            if _is_reparse_path(d) or os.path.islink(d):
                raise ValueError("非法路径：落点目录是链接指向别处")
        except ValueError:
            raise
        except Exception:
            pass          # 判定函数本身不可用（非 Windows/依赖缺失）不拦：containment 已经过一遍
        # 桌面侧自己再判一次名字：绝不只信扩展过滤过
        name = str(filename or "").strip()
        if not name or name in (".", "..") or "/" in name or "\\" in name or name.startswith(".."):
            raise ValueError("filename 必须是纯文件名")
        if not model_routing.is_safe_segment(name):
            raise ValueError("非法文件名")
        full = self._safe_path_in_roots([d], name)
        parent = os.path.dirname(full)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(full, "wb") as f:
            f.write(data or b"")
        return full

    def archive_done(self, dir_name=""):
        """归档完成：daemon 线程触发模型库重扫（全库磁盘遍历，不阻塞桥响应），尽力而为

        dir_name 分流后不再代表路径（本体已经进了 ComfyUI 类型目录，落点凭据是 bundle 令牌，
        释放在桥层做），所以这里允许空串——扩展批量结束恒传 {dirName:''}，重扫只看磁盘，
        本来就没用过 dir_name。老客户端传真实 dirName 行为不变。
        """
        def work():
            try:
                self.scan_models()
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()
        return {"ok": True}

    def _match_version_id(self, meta, vid):
        """元数据 dict 是否命中 version_id（兼容驼峰/下划线/嵌套 version.id）"""
        if not isinstance(meta, dict):
            return False
        for key in ("version_id", "versionId"):
            if str(meta.get(key) or "") == vid and meta.get(key) is not None:
                return True
        v = meta.get("version")
        if isinstance(v, dict) and str(v.get("id") or "") == vid:
            return True
        info = meta.get("info")
        if isinstance(info, dict) and self._match_version_id(info, vid):
            return True
        return False

    def _library_check_cached(self, vid):
        """优先查扫描缓存 rows（O(缓存行数)，无磁盘 IO；含 verId/info 两种命中）"""
        rows = self.model_rows or []
        hits = []
        for r in rows:
            if str(r.get("verId") or "") == vid:
                hits.append(r.get("path") or "")
                continue
            if self._match_version_id(r.get("info") or {}, vid):
                hits.append(r.get("path") or "")
        return [p for p in hits if p]

    def _library_check_disk(self, vid):
        """缓存未命中时 O(n) 遍历模型目录：读 *.civitai.info 与 *.json 比对 version_id"""
        hits = []
        for root in self._models_roots():
            for dirpath, dirnames, filenames in os.walk(root, onerror=lambda e: None):
                dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                for fn in filenames:
                    low = fn.lower()
                    if not (low.endswith(".civitai.info") or low.endswith(".json")):
                        continue
                    if low.endswith(".preview.png"):
                        continue
                    full = os.path.join(dirpath, fn)
                    try:
                        with open(full, "r", encoding="utf-8") as fh:
                            meta = json.load(fh)
                    except Exception:
                        continue
                    if self._match_version_id(meta, vid):
                        hits.append(full)
        return hits

    # ---------------- 扩展：模型下载状态（契约见 docs/extension-model-status.md） ----------------

    @staticmethod
    def _status_id(value):
        s = str(value or "").strip()
        return s if s.isdigit() and s != "0" else ""

    @staticmethod
    def _status_hashes(value):
        """请求里的 SHA256 列表 → 规范的 64 位小写十六进制（去重、最多 8 个）。"""
        out = []
        for raw in (value if isinstance(value, list) else [])[:32]:
            s = str(raw or "").strip().lower()
            if re.fullmatch(r"[a-f0-9]{64}", s) and s not in out:
                out.append(s)
        return out[:8]

    def _status_ids_from_item(self, item):
        """请求项 → (model_id, version_id)。显式字段优先，URL 只做回退解析。"""
        if not isinstance(item, dict):
            return "", ""
        mid = self._status_id(item.get("model_id") or item.get("modelId"))
        vid = self._status_id(item.get("version_id") or item.get("versionId"))
        url = str(item.get("url") or "")
        if url:
            m = re.search(r"/api/download/models/(\d+)", url)
            if m:
                if not vid:
                    vid = self._status_id(m.group(1))
            else:
                m = re.search(r"/models/(\d+)", url)
                if m and not mid:
                    mid = self._status_id(m.group(1))
                m = re.search(r"[?&]modelVersionId=(\d+)", url)
                if m and not vid:
                    vid = self._status_id(m.group(1))
        return mid, vid

    @staticmethod
    def _status_word_list(*values):
        for val in values:
            if isinstance(val, (list, tuple)):
                out = [str(x).strip()[:120] for x in val if str(x).strip()]
                if out:
                    return out[:30]
            elif isinstance(val, str) and val.strip():
                return [val.strip()[:120]]
        return []

    @staticmethod
    def _status_ts_seconds(value):
        try:
            stamp = float(value or 0)
        except (TypeError, ValueError):
            return 0
        if stamp > 1e12:
            stamp /= 1000.0
        return int(stamp) if stamp > 0 else 0

    @classmethod
    def _status_row_ids(cls, row):
        """模型库扫描行 → (model_id, version_id)，兼容驼峰/下划线/嵌套 version。"""
        info = row.get("info") if isinstance(row.get("info"), dict) else {}
        vid = str(row.get("verId") or "")
        if not vid:
            vid = str(info.get("versionId") or info.get("version_id") or "")
            if not vid and isinstance(info.get("version"), dict):
                vid = str(info["version"].get("id") or "")
        mid = str(row.get("modelId") or "")
        if not mid:
            mid = str(info.get("modelId") or info.get("model_id") or info.get("id") or "")
        return cls._status_id(mid), cls._status_id(vid)

    def _status_history_meta(self, row, task_id):
        """历史行的 C 站身份：新行直接读列，老行从 history_assets 快照回填（按 mtime 缓存）。

        历史行本来只记文件名/目录，v2.7.0 起 _record_history 写入 model_id/version_id；
        更早的记录没有这两列，但 _cache_history_task 保存的快照里有（实测含 modelId/version.id）。
        快照缺失时不再猜，交给模型库扫描；这里只做确定性的回填。
        """
        mid = self._status_id(row.get("model_id"))
        vid = self._status_id(row.get("version_id"))
        if mid and vid:
            return mid, vid, {}
        meta = {}
        path = self._history_asset(task_id, ".json")
        try:
            mtime = os.stat(path).st_mtime_ns
        except OSError:
            mtime = 0
        if mtime:
            cached = self._status_hist_meta.get(task_id)
            if cached and cached[0] == mtime:
                meta = cached[1]
            else:
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        meta = json.load(f)
                except Exception:
                    meta = {}
                if not isinstance(meta, dict):
                    meta = {}
                self._status_hist_meta[task_id] = (mtime, meta)
                if len(self._status_hist_meta) > 4000:
                    for key in list(self._status_hist_meta)[:2000]:
                        self._status_hist_meta.pop(key, None)
        if not mid:
            mid = self._status_id(meta.get("modelId") or meta.get("model_id") or meta.get("id"))
        if not vid:
            vid = self._status_id(meta.get("versionId") or meta.get("version_id"))
            if not vid and isinstance(meta.get("version"), dict):
                vid = self._status_id(meta["version"].get("id"))
        if not mid:
            m = re.search(r"/models/(\d+)", str(row.get("model_url") or ""))
            if m:
                mid = self._status_id(m.group(1))
        return mid, vid, meta

    def _status_update_view(self, rec, fallback_mid="", site_url=None):
        """model_updates.json 的原始记录 → 扩展契约里的 update 对象（不重新联网判定）。"""
        if not isinstance(rec, dict):
            return None
        mid = self._status_id(rec.get("model_id")) or fallback_mid
        latest = self._status_id(rec.get("latest_version"))
        latest_url = str(rec.get("url") or "")
        has_update = rec.get("has_update") is True
        if not latest_url and has_update and mid and latest and site_url:
            latest_url = site_url(mid, latest)
        newer = []
        for it in (rec.get("newer_list") or [])[:12]:
            if isinstance(it, dict) and str(it.get("id") or "").isdigit():
                newer.append({"id": str(it.get("id")), "name": it.get("name") or "",
                              "date": it.get("date") or "", "url": it.get("url") or ""})
        return {
            "known": True, "has_update": has_update,
            "other_base": rec.get("other_base") is True,
            "unknown_local": rec.get("unknown") is True,
            "local_version": str(rec.get("local_version") or ""),
            "local_name": str(rec.get("local_name") or ""),
            "latest_version": latest, "latest_name": str(rec.get("latest_name") or ""),
            "latest_url": latest_url if latest else "",
            "behind": int(rec.get("behind") or 0),
            "checked_at": int(rec.get("checked_at") or 0), "newer": newer,
        }

    def model_status(self, items=None, include_updates=True):
        """扩展下载状态：合并模型库 / 下载历史 / 活动任务 / 更新缓存，只读本机数据。

        不联网、不触发 Civitai API。模型库还没扫描过时最多后台触发一次 scan_models()
        （60s 节流）；此时“没找到”一律返回 unknown，绝不把“还没读”说成“没下载”。
        """
        items = items if isinstance(items, list) else []
        import model_routing
        if len(items) > 500:
            return {"ok": False, "msg": "一次最多查询 500 个模型"}
        roots_status = self._model_roots_with_status()
        scanning = bool(self.mm_scan_state.get("running"))
        scanned = str(self.mm_scan_state.get("msg") or "").startswith("扫描完成")
        ready = bool(self.model_rows) or scanned
        if not ready and not scanning:
            usable = any(r.get("status") == "ok" for r in roots_status)
            now = time.time()
            if usable and now - float(getattr(self, "_status_scan_started_at", 0.0) or 0.0) > 60:
                self._status_scan_started_at = now
                try:
                    self.scan_models()
                    scanning = bool(self.mm_scan_state.get("running"))
                except Exception:
                    pass
        if not ready and not scanning:
            if not roots_status:
                miss_reason = "未配置模型目录，无法判断本地是否已下载"
            elif not any(r.get("status") == "ok" for r in roots_status):
                miss_reason = "模型目录不可达，无法判断本地是否已下载"
            else:
                miss_reason = "模型库尚未扫描，无法判断本地是否已下载"
        elif scanning:
            miss_reason = "模型库正在扫描（首次读取可能需要几秒）"
        else:
            miss_reason = "模型库已扫描完成，本机模型库、下载历史与任务队列均未找到该版本"

        lib_by_ver, lib_by_model = {}, {}
        hash_index = {}   # sha256 -> [本地命中记录]；只读侧车/历史已有哈希，不主动扫盘计算

        def add_hashes(rec, values):
            for sha in self._status_hashes(values):
                bucket = hash_index.setdefault(sha, [])
                if rec not in bucket:
                    bucket.append(rec)

        def file_hashes(info, local_path):
            """只把侧车里「确实对应这个本地文件」的哈希绑到它身上。

            侧车里的 files[] 是整个版本的文件列表；多文件版本里拿另一个文件的 SHA256
            判这条路径已下载，会把 local.path 指向内容并不匹配的文件。单文件版本没有歧义；
            多文件版本只认文件名与本地文件一致的那条（改名后的多文件宁可退 unknown）。
            """
            files = info.get("files") if isinstance(info, dict) else None
            files = [f for f in files if isinstance(f, dict)] if isinstance(files, list) else []
            base = os.path.basename(str(local_path or "")).lower()
            out = []
            for f in files:
                sha = (f.get("hashes") or {}).get("SHA256")
                if not sha:
                    continue
                if len(files) > 1:
                    name = os.path.basename(str(f.get("name") or "")).lower()
                    if not base or not name or name != base:
                        continue
                out.append(sha)
            return out

        hist_index = self._download_history_index()
        for row in list(self.model_rows or []):
            mid, vid = self._status_row_ids(row)
            info = row.get("info") if isinstance(row.get("info"), dict) else {}
            row_path = row.get("path") or ""
            path_key = os.path.normcase(os.path.abspath(str(row_path))) if row_path else ""
            hist_stamp, replaced = self._trusted_download_time(hist_index.get(path_key) if path_key else None, row)
            try:
                row_mtime = float(row.get("mtime") or 0)
            except (TypeError, ValueError):
                row_mtime = 0.0
            if row_mtime > 1e12:
                row_mtime /= 1000.0
            down_at = float(hist_stamp or row_mtime or 0)
            down_src = "history" if hist_stamp else ("mtime" if down_at > 0 else "")
            rec = {"source": "library", "model_id": mid, "version_id": vid,
                   "path": row_path, "size": row.get("size") or 0,
                   "model_name": row.get("civitai_name") or row.get("name") or "",
                   "version_name": row.get("ver") or "", "base_model": row.get("base") or "",
                   "base_model_family": model_routing.base_model_family(row.get("base") or ""),
                   "model_type": row.get("type") or row.get("type_filter") or "",
                   "trained_words": self._status_word_list(row.get("trainedWords"), info.get("trainedWords"),
                                                           info.get("trained_words")),
                   "finished_at": row.get("mtime") or 0,
                   "downloaded_at": down_at, "downloaded_src": down_src,
                   "downloaded_replaced": bool(replaced)}
            if vid:
                lib_by_ver.setdefault(vid, []).append(rec)
            if mid:
                lib_by_model.setdefault(mid, []).append(rec)
            add_hashes(rec, file_hashes(info, row.get("path")))

        hist_by_ver, hist_by_model = {}, {}
        for row in self.dl.get_history():
            if row.get("status") != downloader.ST_DONE:
                continue
            tid = str(row.get("id") or "")
            if not tid:
                continue
            mid, vid, meta = self._status_history_meta(row, tid)
            ver = meta.get("version") if isinstance(meta.get("version"), dict) else {}
            base_raw = (row.get("baseModel") or meta.get("baseModel") or ver.get("baseModel") or "")
            rec = {"source": "history", "model_id": mid, "version_id": vid,
                   "file_path": row.get("file_path") or os.path.join(row.get("dest_dir", ""), row.get("filename", "")),
                   "task_id": tid, "size": row.get("total") or 0,
                   "model_name": row.get("modelName") or meta.get("name") or "",
                   "version_name": row.get("versionName") or ver.get("name") or "",
                   "base_model": base_raw,
                   "base_model_family": model_routing.base_model_family(base_raw),
                   "model_type": row.get("modelType") or meta.get("type") or "",
                   "trained_words": self._status_word_list(row.get("trainedWords"), meta.get("trainedWords"),
                                                           meta.get("trained_words"), ver.get("trainedWords")),
                   "finished_at": row.get("finished_at") or row.get("updated_at") or 0,
                   "downloaded_at": self._status_ts_seconds(row.get("finished_at") or row.get("updated_at") or 0),
                   "downloaded_src": "history", "downloaded_replaced": False}
            if vid:
                hist_by_ver.setdefault(vid, []).append(rec)
            if mid:
                hist_by_model.setdefault(mid, []).append(rec)
            hashes = [row.get("actual_sha256"), row.get("expected_sha256")]
            hashes.extend(file_hashes(meta, rec.get("file_path")))
            add_hashes(rec, hashes)

        active = (downloader.ST_PENDING, downloader.ST_DOWNLOADING,
                  downloader.ST_RETRYING, downloader.ST_PAUSED)
        task_by_ver, task_by_model = {}, {}
        for task in list(getattr(self.dl, "tasks", []) or []):
            if getattr(task, "status", "") not in active:
                continue
            ids = self._comments_source_ids(task) or ("", "")
            mid, vid = self._status_id(ids[0]), self._status_id(ids[1])
            if not mid or not vid:
                url_mid, url_vid = self._status_ids_from_item({"url": getattr(task, "url", "")})
                mid, vid = mid or url_mid, vid or url_vid
            rec = {"task_id": getattr(task, "id", ""), "model_id": mid, "version_id": vid,
                   "status": getattr(task, "status", ""), "progress": float(getattr(task, "progress", 0) or 0),
                   "filename": getattr(task, "filename", ""), "dest_dir": getattr(task, "dest_dir", "")}
            if vid:
                task_by_ver.setdefault(vid, []).append(rec)
            if mid:
                task_by_model.setdefault(mid, []).append(rec)

        upd_by_ver, upd_by_model, upd_by_lv, upd_count = {}, {}, {}, 0
        if include_updates:
            for rec in (self._updates.get("items") or {}).values():
                if not isinstance(rec, dict):
                    continue
                mid = self._status_id(rec.get("model_id"))
                lv = self._status_id(rec.get("local_version"))
                if not mid and not lv:
                    continue
                upd_count += 1
                if lv and lv not in upd_by_lv:
                    upd_by_lv[lv] = rec       # 下载链接只有版本 ID 时兜底（版本 ID 全局唯一）
                if mid and lv:
                    prev = upd_by_ver.get((mid, lv))
                    if prev is None or (rec.get("has_update") is True and prev.get("has_update") is not True):
                        upd_by_ver[(mid, lv)] = rec
                if mid:
                    upd_by_model.setdefault(mid, []).append(rec)

        exists_cache = {}
        def path_exists(path):
            p = str(path or "")
            if not p:
                return False
            if p not in exists_cache:
                try:
                    exists_cache[p] = os.path.isfile(p)
                except OSError:
                    exists_cache[p] = False
            return exists_cache[p]

        def entries_exist(entries):
            return any(path_exists(e.get("path") or e.get("file_path")) for e in entries)

        def grouped_versions(entries, limit=20):
            """同版本多文件合并成一条；优先有文件的落点。"""
            groups, order = {}, []
            for e in entries:
                vid = e.get("version_id") or ""
                key = vid or ("path:" + str(e.get("path") or e.get("file_path") or ""))
                g = groups.get(key)
                if g is None:
                    g = groups[key] = {"version_id": vid, "version_name": e.get("version_name") or "",
                                       "model_name": e.get("model_name") or "", "base_model": e.get("base_model") or "",
                                       "base_model_family": e.get("base_model_family") or "",
                                       "model_type": e.get("model_type") or "",
                                       "trained_words": list(e.get("trained_words") or []),
                                       "source": e.get("source") or "", "paths": [], "entries": [],
                                       "size": 0, "finished_at": 0, "downloaded_at": 0.0,
                                       "downloaded_src": "", "downloaded_replaced": False}
                    order.append(key)
                if not g.get("model_type") and e.get("model_type"):
                    g["model_type"] = e.get("model_type") or ""
                if not g.get("trained_words") and e.get("trained_words"):
                    g["trained_words"] = list(e.get("trained_words") or [])
                p = e.get("path") or e.get("file_path") or ""
                if p and p not in g["paths"]:
                    g["paths"].append(p)
                g["entries"].append(e)
                g["size"] = max(int(g["size"] or 0), int(e.get("size") or 0))
                g["finished_at"] = max(int(g["finished_at"] or 0), int(e.get("finished_at") or 0))
                dl_at = float(e.get("downloaded_at") or 0)
                if dl_at > float(g.get("downloaded_at") or 0):
                    g["downloaded_at"] = dl_at
                    g["downloaded_src"] = e.get("downloaded_src") or ""
                elif not g.get("downloaded_src") and e.get("downloaded_src"):
                    g["downloaded_src"] = e.get("downloaded_src") or ""
                if e.get("downloaded_replaced"):
                    g["downloaded_replaced"] = True
                if not g.get("version_name") and e.get("version_name"):
                    g["version_name"] = e.get("version_name")
                if not g.get("model_name") and e.get("model_name"):
                    g["model_name"] = e.get("model_name")
                if not g.get("base_model") and e.get("base_model"):
                    g["base_model"] = e.get("base_model")
                    g["base_model_family"] = e.get("base_model_family") or g.get("base_model_family") or ""
                elif not g.get("base_model_family") and e.get("base_model_family"):
                    g["base_model_family"] = e.get("base_model_family")
                if e.get("source") == "library" and not g.get("source"):
                    g["source"] = "library"
            out = []
            for key in order:
                g = groups[key]
                g["exists"] = entries_exist(g["entries"])
                g["path"] = g["paths"][0] if g["paths"] else ""
                g.pop("entries", None)
                out.append(g)
            out.sort(key=lambda x: (0 if x.get("exists") else 1,
                                    -int(x.get("finished_at") or 0)))
            return out[:limit]

        def local_view(group):
            if not group:
                return None
            return {"source": group.get("source") or "", "version_id": group.get("version_id") or "",
                    "version_name": group.get("version_name") or "", "model_name": group.get("model_name") or "",
                    "base_model": group.get("base_model") or "",
                    "base_model_family": group.get("base_model_family") or "",
                    "model_type": group.get("model_type") or "",
                    "trained_words": list(group.get("trained_words") or []),
                    "path": group.get("path") or "",
                    "paths": list(group.get("paths") or []), "file_count": len(group.get("paths") or []),
                    "size": int(group.get("size") or 0), "exists": bool(group.get("exists")),
                    "downloaded_at": int(float(group.get("downloaded_at") or 0)),
                    "downloaded_src": group.get("downloaded_src") or "",
                    "downloaded_replaced": bool(group.get("downloaded_replaced"))}

        results = []
        disp_all = model_dispositions.all_records()
        disp_by_ver = {k[2:]: rec for k, rec in disp_all.items() if k.startswith("v:")}
        disp_by_model = {k[2:]: rec for k, rec in disp_all.items() if k.startswith("m:")}
        now_ts = time.time()

        def disposition_for(mid, vid):
            """处置标记视图：先精确版本键后模型键。EA 已过解锁时间时降级为 expired（不下覆盖状态）。"""
            rec = disp_by_ver.get(str(vid or "")) or disp_by_model.get(str(mid or ""))
            if not rec:
                return None
            view = {"kind": str(rec.get("kind") or ""), "name": str(rec.get("name") or ""),
                    "deadline": int(rec.get("deadline") or 0), "at": int(rec.get("at") or 0)}
            if view["kind"] == "early_access" and view["deadline"] and view["deadline"] <= now_ts:
                view["expired"] = True
            return view

        for raw in items:
            mid, vid = self._status_ids_from_item(raw)
            if not mid and not vid:
                results.append({"model_id": "", "version_id": "", "state": "unknown",
                                "version_matched": False, "matched": "none",
                                "local": None, "local_versions": [], "download": None,
                                "history": None, "update": None, "disposition": None,
                                "reason": "缺少模型 ID"})
                continue

            lib_exact = list(lib_by_ver.get(vid, [])) if vid else []
            hist_exact = list(hist_by_ver.get(vid, [])) if vid else []
            all_exact = lib_exact + hist_exact
            exact_alive = entries_exist(all_exact) if all_exact else False

            lib_model = list(lib_by_model.get(mid, [])) if mid else []
            hist_model = list(hist_by_model.get(mid, [])) if mid else []
            model_versions = grouped_versions(lib_model + hist_model)
            exact_group = next((g for g in model_versions if vid and g.get("version_id") == vid), None)

            exact_tasks = list(task_by_ver.get(vid, [])) if vid else []
            model_tasks = list(task_by_model.get(mid, [])) if mid else []

            update_rec = None
            if vid:
                update_rec = upd_by_ver.get((mid, vid)) if mid else None
                if update_rec is None:
                    update_rec = upd_by_lv.get(vid)
            if update_rec is None and not vid and mid:
                recs = upd_by_model.get(mid) or []
                update_rec = next((r for r in recs if r.get("has_update") is True), recs[0] if recs else None)
            update = self._status_update_view(update_rec, mid, self._site_url) if include_updates else None

            history_rec = next((e for e in hist_exact if path_exists(e.get("file_path"))), None)
            history_view = None
            if history_rec:
                history_view = {"task_id": history_rec.get("task_id") or "",
                                "finished_at": history_rec.get("finished_at") or 0,
                                "file_path": history_rec.get("file_path") or "",
                                "file_exists": True}
            elif hist_exact:
                history_view = {"task_id": hist_exact[0].get("task_id") or "",
                                "finished_at": hist_exact[0].get("finished_at") or 0,
                                "file_path": hist_exact[0].get("file_path") or "",
                                "file_exists": False}

            download = None
            if exact_tasks:
                t = exact_tasks[0]
                download = {"status": t.get("status") or "", "progress": round(float(t.get("progress") or 0), 1),
                            "task_id": t.get("task_id") or "", "filename": t.get("filename") or "",
                            "dest_dir": t.get("dest_dir") or "", "version_matched": True,
                            "task_count": len(exact_tasks)}
            elif model_tasks:
                t = model_tasks[0]
                download = {"status": t.get("status") or "", "progress": round(float(t.get("progress") or 0), 1),
                            "task_id": t.get("task_id") or "", "filename": t.get("filename") or "",
                            "dest_dir": t.get("dest_dir") or "", "version_matched": False,
                            "task_count": len(model_tasks)}

            # 哈希回退：版本 ID 缺失/文件改名时，用请求里的 SHA256 认内容。只在精确版本没有命中
            # 时启用；候选必须文件仍在，且只认侧车/历史里已有的哈希（不扫盘算哈希）。
            req_hashes = self._status_hashes(raw.get("hashes")) if isinstance(raw, dict) else []
            hash_hits = []
            if req_hashes and not exact_alive:
                seen_paths = set()
                for sha in req_hashes:
                    for rec in hash_index.get(sha, []):
                        p = rec.get("path") or rec.get("file_path") or ""
                        if not p or p in seen_paths or not path_exists(p):
                            continue
                        seen_paths.add(p)
                        hash_hits.append(rec)
                hash_hits.sort(key=lambda r: 0 if r.get("source") == "library" else 1)
            hash_group = grouped_versions(hash_hits)[0] if hash_hits else None
            if hash_group and history_view is None:
                hrec = next((e for e in hash_hits if e.get("source") == "history"), None)
                if hrec:
                    history_view = {"task_id": hrec.get("task_id") or "",
                                    "finished_at": hrec.get("finished_at") or 0,
                                    "file_path": hrec.get("file_path") or "",
                                    "file_exists": True}

            exact_group = exact_group or (grouped_versions(all_exact, limit=1)[0] if all_exact else None)
            # 精确版本只剩记录、文件已不在时，local 必须让给真正命中的哈希文件，
            # 否则 state=downloaded 却把路径指向一个不存在的文件。
            local_group = hash_group if (hash_group and (not exact_group or not exact_group.get("exists"))) else exact_group
            local = local_view(local_group) if local_group else None
            if local is None and model_versions:
                local = local_view(model_versions[0])

            if vid and exact_tasks:
                state, matched = "downloading", "version"
            elif vid and exact_alive:
                state, matched = ("update_available" if update and update.get("has_update") else "downloaded"), "version"
            elif hash_group:
                # 内容命中：本地确实有这份文件；只有版本 ID 也一致时才把更新记录算在它头上
                hit_vid = str(hash_group.get("version_id") or "")
                state = "update_available" if (update and update.get("has_update")
                                               and (not hit_vid or hit_vid == vid)) else "downloaded"
                matched = "hash"
            elif model_tasks:
                # 走到这里说明活动任务不是这个版本（精确命中已在上面处理），按模型级如实报
                state, matched = "downloading", "model"
            elif vid and all_exact:
                # 本地有这条版本的记录，但文件已经不在了：不能报“未下载”也不能报“已下载”
                state, matched = "not_downloaded", "none"
            elif model_versions:
                state, matched = ("update_available" if update and update.get("has_update") else "downloaded"), "model"
                if vid:
                    state = "other_version"
            elif not ready or scanning:
                state, matched = "unknown", "none"
            else:
                state, matched = "not_downloaded", "none"

            # 处置标记只在「本机没有」时说话：文件后来真下下来了，已下载等正面状态优先。
            disposition = disposition_for(mid, vid)
            if disposition and state in ("not_downloaded", "unknown"):
                if disposition.get("kind") == "paid_permanent":
                    state, matched = "paid_permanent", "disposition"
                elif disposition.get("kind") == "early_access" and not disposition.get("expired"):
                    state, matched = "early_access", "disposition"

            reason = ""
            if state == "unknown":
                reason = miss_reason
            elif state == "other_version":
                reason = "本机有这个模型的 %d 个其他版本，但没有请求的版本 %s" % (len(model_versions), vid)
            elif state == "downloading" and matched == "model":
                reason = "该模型的其他版本正在下载"
            elif matched == "hash":
                reason = "按 SHA256 命中本地文件（版本 ID 缺失或文件已改名）"
            elif state == "not_downloaded":
                if vid and all_exact:
                    reason = "本地有该版本的记录，但文件已不在（模型库/历史路径均不可用）"
                else:
                    reason = miss_reason
                    if history_view and not history_view.get("file_exists"):
                        reason += "；下载历史里有记录，但文件已不在原路径"
            if vid and not exact_alive and model_versions and state == "other_version" and history_view and not history_view.get("file_exists"):
                reason += "；历史记录指向的文件已不在"

            local_versions = list(model_versions)
            if hash_group and not any(g.get("version_id") == hash_group.get("version_id") and hash_group.get("version_id")
                                      for g in local_versions):
                local_versions.insert(0, hash_group)
            if exact_group and not any(g.get("version_id") == exact_group.get("version_id") and exact_group.get("version_id")
                                       for g in local_versions):
                local_versions.insert(0, exact_group)

            local_dl_at = int(float((local or {}).get("downloaded_at") or 0))
            trial = model_trials.trial_view(
                (local or {}).get("path") or "", local_dl_at,
                exists=bool((local or {}).get("exists")),
                downloaded_state=state in ("downloaded", "update_available", "other_version"),
                now=now_ts) if local else None

            results.append({
                "model_id": mid, "version_id": vid, "state": state,
                "version_matched": bool(vid and exact_alive),
                "matched": matched,
                "local": local, "local_versions": local_versions,
                "downloaded_at": local_dl_at,
                "downloaded_src": (local or {}).get("downloaded_src") or "",
                "trial": trial,
                "download": download, "history": history_view,
                "update": update, "reason": reason,
                "disposition": disposition,
            })

        return {"ok": True, "generated_at": int(time.time()),
                "library": {"ready": bool(ready), "scanning": scanning,
                            "count": len(self.model_rows or []),
                            "roots": [{"path": r.get("path") or "", "status": r.get("status") or "",
                                       "error": r.get("error") or ""} for r in roots_status]},
                "updates": {"checked_at": int(self._updates.get("checked_at") or 0),
                            "available": bool(upd_count), "records": upd_count},
                "items": results}

    def _trial_allowed_paths(self):
        """试跑标记只认本机模型库 / 已完成下载历史里的路径，不接受任意路径。"""
        paths = set()
        rows = list(getattr(self, "model_rows", None) or [])
        scan_rows = list((getattr(self, "mm_scan_state", None) or {}).get("rows") or [])
        for row in rows + scan_rows:
            if not isinstance(row, dict):
                continue
            key = model_trials.normalize_path(row.get("path"))
            if key:
                paths.add(key)
        dl = getattr(self, "dl", None)
        if dl is not None:
            try:
                history = dl.get_history() or []
            except Exception:
                history = []
            for row in history:
                if not isinstance(row, dict) or row.get("status") != downloader.ST_DONE:
                    continue
                p = row.get("file_path") or os.path.join(row.get("dest_dir") or "", row.get("filename") or "")
                key = model_trials.normalize_path(p)
                if key:
                    paths.add(key)
        return paths

    def get_model_trial_marks(self):
        """桌面资源库读取共享试跑标记（localStorage 旧数据由前端首次导入）。"""
        return {"ok": True, "marks": model_trials.all_marks()}

    def import_model_trial_marks(self, marks):
        """把旧版桌面 localStorage 里的试跑标记一次性合并到共享状态。"""
        return model_trials.import_marks(marks)

    def set_model_trial_mark(self, path, done=True):
        """桌面页面与扩展共用的试跑标记写入口；返回写入后的状态。"""
        raw = str(path or "").strip()
        if not raw:
            return {"ok": False, "msg": "路径无效"}
        key = model_trials.normalize_path(raw)
        allowed = self._trial_allowed_paths()
        if key not in allowed and key not in model_trials.all_marks():
            return {"ok": False, "msg": "只能标记模型库或下载历史里的本地模型"}
        result = model_trials.set_mark(raw, bool(done))
        if result.get("ok"):
            result["path"] = raw
        return result

    def library_check(self, version_id):
        """模型库检查：version_id 转 str 比较；先缓存后磁盘（注释注明性能特征）"""
        vid = str(version_id or "").strip()
        if not vid:
            return {"ok": True, "found": False, "paths": []}
        try:
            paths = self._library_check_cached(vid)
            if not paths:
                paths = self._library_check_disk(vid)
        except Exception:
            return {"ok": True, "found": False, "paths": []}
        return {"ok": True, "found": bool(paths), "paths": paths}

    def parse_image_models(self, url):
        """C 站图片链接 → 图片页用到的模型列表（__NEXT_DATA__ 提取 resources）"""
        import re
        m = re.match(r"https?://(?:civitai\.red|civitai\.com)/images/(\d+)", (url or "").strip())
        if not m:
            return json.dumps({"ok": False, "msg": "不是 C 站图片链接（需 civitai.red/com/images/{id}）"})
        iid = m.group(1)
        html = None
        for host in ("civitai.com", "civitai.red"):
            try:
                import requests
                r = requests.get("https://%s/images/%s" % (host, iid),
                                 headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
                                          "Accept-Language": "zh-CN,zh;q=0.9"},
                                 timeout=20)
                if r.status_code == 200:
                    html = r.text
                    break
            except Exception:
                continue
        if not html:
            return json.dumps({"ok": False, "msg": "图片页获取失败（可能被反爬拦截）"})
        mm = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.S)
        if not mm:
            return json.dumps({"ok": False, "msg": "页面解析失败"})
        try:
            data = json.loads(mm.group(1))
        except Exception as e:
            return json.dumps({"ok": False, "msg": "页面数据解析失败: %s" % e})
        resources = self._find_image_resources(data) or []
        out = []
        for r in resources:
            out.append({
                "modelId": r.get("modelId"),
                "versionId": r.get("modelVersionId") or r.get("versionId"),
                "name": r.get("modelName") or r.get("name") or "",
                "type": r.get("modelType") or r.get("type") or "",
                "versionName": r.get("versionName") or "",
            })
        return json.dumps({"ok": True, "imageId": iid, "resources": out}, ensure_ascii=False)

    def _find_image_resources(self, obj):
        """递归查找 resources 数组（元素含 modelVersionId）"""
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k == "resources" and isinstance(v, list) and v and isinstance(v[0], dict) and v[0].get("modelVersionId"):
                    return v
                r = self._find_image_resources(v)
                if r:
                    return r
        elif isinstance(obj, list):
            for v in obj:
                r = self._find_image_resources(v)
                if r:
                    return r
        return None

    _MODEL_FILE_EXTS = (".safetensors", ".ckpt", ".pt", ".pth", ".gguf", ".bin")
    """「批量下载全部模型」防重复索引认的扩展名（与历史行为同一张表）。"""

    def _batch_existing_model_names(self):
        """图片页批量下载的「本地已有同名文件」索引（小写文件名集合）。

        扫描范围必须跟着分流一起改：开启分流后模型本体落在
        `<comfyui_models_root>\\<类型key>\\<模型名>\\` 里，只 walk `download_dir`
        就永远看不见它们 → 每次点按钮都会把同一个模型重复下一遍（分流越正常，重复下载越多）。
        未开启分流时逐字保持旧行为：只扫 download_dir，不碰模型库（否则会因同名文件多跳过）。
        """
        roots = []
        base = str(self.cfg.get("download_dir") or "").strip()
        if base and os.path.isdir(base):
            roots.append(base)
        if self.cfg.get("route_by_type"):
            # _models_roots() 已包含有效的 comfyui_models_root（不再以分流开关为门限），
            # 复用同一判定，绝不在这条链路上再抄一遍根目录规则（两处门限早晚会分叉）。
            roots.extend(r for r in (self._models_roots() or []) if r)
        out = set()
        seen = set()
        for root in roots:
            key = os.path.normcase(os.path.abspath(root))
            if key in seen:
                continue
            seen.add(key)
            for dp, dn, fns in os.walk(root, onerror=lambda e: None):
                dn[:] = [d for d in dn if not d.lower().endswith(".images")]
                for fn in fns:
                    if fn.lower().endswith(self._MODEL_FILE_EXTS):
                        out.add(fn.lower())
        return out

    @requires_civitai_key("json")
    def download_image_models(self, url):
        """图片页全部模型批量入队：本地已存在同名文件则跳过"""
        import downloader
        res = json.loads(self.parse_image_models(url))
        if not res.get("ok"):
            return json.dumps(res)
        base = self.cfg.get("download_dir") or ""
        existing = self._batch_existing_model_names()
        batch = {"batch_id": uuid.uuid4().hex, "batch_started_at": time.time()}
        added, skipped = 0, 0
        detail = []
        for r in res.get("resources") or []:
            mid, vid = r.get("modelId"), r.get("versionId")
            if not mid and not vid:
                continue
            model = None
            try:
                if mid:
                    model = self.api.get_model(mid)
                    vs = model.get("modelVersions") or []
                    version = self.api.get_model_version(vs[0]["id"]) if vs else None
                else:
                    version = self.api.get_model_version(vid)
                if not version:
                    continue
                # pick_file 返回 (file, index)：以前直接拿元组去 f["name"] 必抛 TypeError，
                # 又被下面的 except 吞掉，导致本功能永远入队 0 个还报「成功」。
                f = self.api.pick_file(version)[0]
                if not f:
                    continue
                # 只有图片页资源 id（没有 modelId）时也把模型对象取回来：分流要用 model.type 判类型、
                # 用 model.name 算目录名，缺了它就只能退回「按文件类型/base_model 猜」。拿不到就当 None，
                # 由 _route_dest_dir 内部降级，绝不让这条链路因为一次 get_model 失败而整条资源报错。
                if model is None:
                    vmid = (version.get("modelId")
                            or (version.get("model") or {}).get("id") or "")
                    if vmid:
                        try:
                            model = self.api.get_model(vmid)
                        except Exception:
                            model = None
                fname = f["name"]
                if fname.lower() in existing:
                    skipped += 1
                    detail.append({"name": r.get("name") or fname, "type": r.get("type") or "",
                                   "status": "skip"})
                    continue
                dl_url = self.api.build_download_url(version["id"], f.get("id"))
                # 落点解析与 parse_urls / _enqueue_one 同源：这条是桌面自身 UI 发起的下载，
                # 不受扩展 caps 门限约束，直接按类型分流（拿不到落点就保持现有落盘）。
                routed, route_reason, route_source = self._route_dest_dir(
                    model, version, f, os.path.splitext(fname)[0])
                tdir = (routed or self._download_target_state()[0] or base or "").strip()
                dup = self._download_duplicate(
                    version.get("id"), f.get("id"), (f.get("hashes") or {}).get("SHA256"),
                    fname, tdir)
                if dup:
                    skipped += 1
                    detail.append({"name": r.get("name") or fname, "type": r.get("type") or "",
                                   "status": "skip", "msg": self._download_duplicate_msg(dup)})
                    existing.add(fname.lower())
                    continue
                size_bytes, size_known = self._preflight_file_size(f)
                blockers, warnings = self._download_placement_check(
                    tdir, fname, size_bytes, size_known)
                if blockers:
                    detail.append({"name": r.get("name") or fname, "type": r.get("type") or "",
                                   "status": "fail", "msg": "；".join(blockers)})
                    continue
                task = downloader.DownloadTask(
                    url=dl_url,
                    dest_dir=base or "",
                    filename=fname,
                    info={**batch, "modelName": r.get("name") or fname,
                          "versionName": r.get("versionName") or "",
                          "route_reason": route_reason, "route_source": route_source},
                )
                if routed:
                    task.info["routed_dir"] = routed    # downloader._resolve_dest 认它，压过全局目标
                self.dl.add_task(task)
                added += 1
                existing.add(fname.lower())
                detail.append({"name": r.get("name") or fname, "type": r.get("type") or "",
                               "status": "add", "dest_dir": routed or "",
                               "route_reason": route_reason})
            except Exception as e:
                # 单个资源失败不能整批静默：详情里留下原因，用户才看得见为什么没下
                detail.append({"name": r.get("name") or str(mid or vid), "type": r.get("type") or "",
                               "status": "fail", "msg": str(e)[:160]})
                continue
        return json.dumps({"ok": True, "added": added, "skipped": skipped,
                           "total": len(res.get("resources") or []), "detail": detail},
                          ensure_ascii=False)

    def get_rename_default(self, path):
        info = {}
        try:
            source=model_manager.find_info_file(path)
            if source:
                with open(source,encoding="utf-8") as f:info=json.load(f)
        except Exception: pass
        return model_naming.download_name(self.cfg, {"name":os.path.basename(path)}, info.get("name") or "", model_naming.version_name(info))

    def rename_file(self, path, new_name):
        """右键自定义重命名：主文件 + 附属（preview/json/info/txt）同步改名"""
        import model_manager as mm
        path = (path or "").strip()
        new_name = (new_name or "").strip()
        if not path or not os.path.isfile(path):
            return {"ok": False, "msg": "文件不存在"}
        d = os.path.dirname(path)
        old_base = os.path.splitext(os.path.basename(path))[0]
        ext = os.path.splitext(os.path.basename(path))[1] or ".safetensors"
        # 只有用户输入以真实模型扩展名结尾时才视为自带扩展名，否则一律追加原扩展名
        # （避免输入含点（如 "v1.8 xxx"、"2026.8.15 xxx"）被 splitext 误判吃掉扩展名）
        _KNOWN_EXT = (".safetensors", ".ckpt", ".pt", ".pth", ".sft", ".safetensors", ".bin",
                      ".onnx", ".gguf", ".patch")
        if new_name.lower().endswith(_KNOWN_EXT):
            new_base = new_name
            new_name = os.path.splitext(new_name)[0]
        else:
            new_base = new_name + ext
        if self.cfg.get("filename_include_version"):
            meta = {}
            try:
                info_path=mm.find_info_file(path)
                if info_path:
                    with open(info_path,encoding="utf-8") as f:meta=json.load(f)
            except Exception: pass
            new_name=model_naming.append_version(new_name,model_naming.version_name(meta),True)
            new_base=new_name+ext
        new_name = mm.sanitize_filename(new_name) or old_base
        new_base = mm.sanitize_filename(new_base) or (old_base + ext)
        new_path = os.path.join(d, new_base)
        if os.path.abspath(new_path).lower() == os.path.abspath(path).lower():
            return {"ok": False, "msg": "文件名未变化"}
        if os.path.exists(new_path):
            return {"ok": False, "msg": "目标文件已存在"}
        ok,messages=mm.rename_model_bundle(path,new_path)
        if not ok:return {"ok":False,"msg":"；".join(messages)}
        self._relocate_model(path,new_path)
        self._ops_record("rename", "重命名 %s" % os.path.basename(path),
                         [{"old": path, "new": new_path}], True)
        return {"ok":True,"path":new_path,"msg":"已重命名为 "+new_base}

    def rm_file(self, path):
        """右键删除：移入回收站（含附属文件）"""
        if posix_compat.IS_WINDOWS:
            from gui import _recycle_to_trash
        path = (path or "").strip()
        if not path or not os.path.exists(path):
            return {"ok": False, "msg": "文件不存在"}
        try:
            if posix_compat.IS_WINDOWS:
                ok = _recycle_to_trash([path])
            else:
                ok = posix_compat.trash([path])
        except Exception as e:
            return {"ok": False, "msg": "删除失败: %s" % e}
        if not ok:
            return {"ok": False, "msg": "删除失败"}
        d = os.path.dirname(path)
        base = os.path.splitext(os.path.basename(path))[0]
        # .part 是下载临时文件：它的 splitext 基名正好是成品模型名，按同名清侧车会误删
        # 成品模型的 .civitai.info/.json。临时文件只回收自己。
        sidecars = []
        if not path.lower().endswith(".part"):
            sidecars = [os.path.join(d, base + s) for s in
                        (".preview.png", ".preview.jpg", ".preview.webp",
                         ".txt", ".json", ".civitai.info", ".cft.json", _COMMENTS_SIDECAR_SUFFIX)
                        if os.path.exists(os.path.join(d, base + s))]
        try:
            if sidecars:
                if posix_compat.IS_WINDOWS:
                    _recycle_to_trash(sidecars)
                else:
                    posix_compat.trash(sidecars)
        except Exception:
            pass
        undoable = trash_restore.available()
        self._ops_record("delete", "删除 %s" % os.path.basename(path),
                         [{"old": path}] + [{"old": item} for item in sidecars],
                         undoable, {"trash": "system" if undoable else "system-no-restore"})
        return {"ok": True, "msg": "已移入回收站"}

    def _detail_cache_path(self, url, size=512):
        import hashlib
        # 档位在这一句里夹一次：读（_url_thumb_b64）与写（get_cover_b64）必须算出同一个键。
        # 以前只有写侧夹过 64..1024，读侧原样拼键，越界的 size 会永远读不到自己刚写下的那张。
        size = _thumb_size(size)
        # 键取「源图 URL + 档位」而不是那一串 params：同一帧的 original=true 与 width=512 是同一张图。
        # 详情前端补图时传给 get_cover_b64 的已经是后端改写过的缩略档，与后台入盘用的原链不同串，
        # 各算各的键等于同一帧取两次、落两份，第二次打开详情还多跑一趟网络。
        try:
            import image_gallery
            src = image_gallery.original_url(str(url))
        except Exception:
            src = str(url)
        key = hashlib.sha256((str(size) + ":" + src).encode()).hexdigest()
        return os.path.join(config.APP_DIR, "detail_thumb_cache", key + ".jpg")

    def _url_thumb_b64(self, url, size):
        """只读在线缩略图的磁盘缓存：命中返回 b64，绝不在这里发网络请求。

        瀑布流首屏 RPC 必须保持快，所以未命中时不"顺手补一张"——由调用方把远程 URL 交给浏览器并行加载，
        另外排一次后台入盘（_warm_url_thumb），下次就是纯本地。"""
        if self.cfg.get("cache_detail_images", True) is False:
            return ""
        try:
            import base64
            p = self._detail_cache_path(url, size)
            if not os.path.isfile(p) or _is_reparse_path(p):
                return ""
            with open(p, "rb") as f:
                data = f.read()
            return base64.b64encode(data).decode() if data else ""
        except OSError:
            return ""

    def _thumb_warm_registry(self):
        reg = getattr(self, "_thumb_warm", None)
        if reg is None:
            import queue
            reg = {"lock": threading.Lock(), "queue": queue.Queue(), "pending": set(), "thread": None}
            self._thumb_warm = reg
        return reg

    def _warm_url_thumb(self, url, size):
        """把一张远程缩略图排进后台入盘队列（同一 URL 只排一次、队列有界、单线程串行）。

        不抢首屏带宽：浏览器已经会去拉这一帧，我们只是同时留一份磁盘副本。"""
        if self.cfg.get("cache_detail_images", True) is False:
            return
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            return
        reg = self._thumb_warm_registry()
        size = _thumb_size(size)
        key = "%d:%s" % (size, url)
        with reg["lock"]:
            if key in reg["pending"] or len(reg["pending"]) >= 256:
                return
            reg["pending"].add(key)
            if reg["thread"] is None:
                reg["thread"] = threading.Thread(target=self._thumb_warm_worker, args=(reg,), daemon=True)
                reg["thread"].start()
            # put 必须在锁内：worker 的收工判定是「取锁后再看队列是否还空」，
            # 落在锁外就出现「worker 刚置 None 收工、这一单才被挂上」的孤儿——没人取，键也永久留在
            # pending 里，同一个 URL 以后再也排不进去（曾实测到 256 键攒满后整条入盘链路哑掉）。
            reg["queue"].put((url, size, key))

    def _thumb_warm_worker(self, reg):
        """串行入盘：取字节 + 校验 + 落盘全复用 get_cover_b64，失败只返回 '' 不抛。"""
        while True:
            try:
                url, size, key = reg["queue"].get(timeout=5)
            except Exception:
                with reg["lock"]:
                    if not reg["queue"].empty():
                        continue
                    reg["thread"] = None
                return
            try:
                self.get_cover_b64(url, size)
            except Exception:
                pass
            finally:
                with reg["lock"]:
                    reg["pending"].discard(key)

    def get_cover_b64(self, url, size=512, timeout=15):
        """详情只缓存缩略图，关闭选项后不读写缓存，不自动保存原图。"""
        import io
        import base64
        import urllib.request
        from urllib.parse import urlsplit, urlunsplit
        size = _thumb_size(size)
        cap = _THUMB_FETCH_CAP   # 缩略图专用闸，不跟 config.image_max_mb（那是原图归档预算，可低至 1MB）
        try:
            parsed = urlsplit(str(url))
            if parsed.scheme not in ("http", "https"):
                return ""
            cache = self._detail_cache_path(url, size)
            enabled = self.cfg.get("cache_detail_images", True)
            if enabled and os.path.isfile(cache) and not _is_reparse_path(cache):
                with open(cache, "rb") as f:
                    return base64.b64encode(f.read()).decode()
            # C 站 CDN 直接请求缩略版本，其他图片也只落盘压缩后的 512px 图。
            request_url = url
            if parsed.hostname == "image.civitai.com":
                request_url = re.sub(r"/(?:width|original=true)[^/]*/", "/width=%d/" % size, url)
            req = urllib.request.Request(request_url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://civitai.com/"})
            handlers = []
            if self.cfg.get("proxy_enabled") and self.cfg.get("proxy_address"):
                proxy = self.cfg["proxy_address"]
                handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
            # 墙钟斩断（与 _download_video 同一条理由）：socket timeout 只在两次 read 之间生效，
            # 一条每次吐一点的慢流能永远不触发它——而这里是**唯一的入盘 worker**，被钉住就等于
            # pending 攒满 256 后整条磁盘缓存链路哑掉，界面上表现为「第二次打开还是要回源」。
            acc = bytearray()
            floor = time.monotonic() + max(20, int(timeout) * 4)
            with urllib.request.build_opener(*handlers).open(req, timeout=timeout) as resp:
                while True:
                    if time.monotonic() > floor:
                        return ""
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    acc += chunk
                    if len(acc) > cap:
                        return ""
            data = bytes(acc)
            from PIL import Image
            with Image.open(io.BytesIO(data)) as image:
                image = image.convert("RGB")
                image.thumbnail((size, size))
                buf = io.BytesIO()
                image.save(buf, "JPEG", quality=(96 if size>=1024 else 82), subsampling=(0 if size>=1024 else 2))
            data = buf.getvalue()
            if enabled:
                with config._json_write_lock:
                    cache = self._detail_cache_path(url, size)
                    os.makedirs(os.path.dirname(cache), exist_ok=True)
                    import tempfile
                    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(cache), suffix=".tmp")
                    try:
                        with os.fdopen(fd, "wb") as f:
                            f.write(data)
                        os.replace(tmp, cache)
                    finally:
                        if os.path.exists(tmp): os.unlink(tmp)
            return base64.b64encode(data).decode()
        except Exception:
            return ""

    def _model_roots(self):
        roots = self.cfg.get("models_dirs") or [self.cfg.get("models_dir") or self.cfg.get("download_dir") or ""]
        if isinstance(roots, str):
            roots = [roots]
        return [r for r in roots if isinstance(r, str) and os.path.isdir(r)]

    def _model_index(self, refresh=False):
        """本地模型索引：优先吃已扫描的 model_rows；没有扫描结果才 walk 一次并缓存。"""
        import model_deps
        rows = getattr(self, "model_rows", None) or []
        roots = self._model_roots()
        key = (id(rows), len(rows),
               tuple(os.path.normcase(os.path.abspath(r)) for r in roots))
        if not refresh:
            cache = getattr(self, "_model_index_cache", None)
            if (cache is not None and getattr(self, "_model_index_key", None) == key
                    and getattr(self, "_model_index_rows", None) is rows):
                return cache
        index = model_deps.build_index(rows) if rows else model_deps.build_walk_index(roots)
        self._model_index_cache = index
        self._model_index_key = key
        self._model_index_rows = rows
        return index

    @staticmethod
    def _public_comfy_status(status):
        """去掉内部的大映射表，只给 UI 摘要。"""
        out = {k: v for k, v in (status or {}).items()
               if k not in ("manager", "packs", "available")}
        out["available_count"] = len((status or {}).get("available") or [])
        return out

    def _comfy_runtime_status(self, refresh=False):
        import comfy_runtime
        import time
        cache = getattr(self, "_comfy_status_cache", None)
        if (not refresh and isinstance(cache, dict)
                and time.time() - float(cache.get("at") or 0) < 30):
            return cache.get("status") or {}
        status = comfy_runtime.runtime_status(self.cfg, refresh=refresh)
        self._comfy_status_cache = {"at": time.time(), "status": status}
        return status

    def comfy_runtime_status(self, refresh=False):
        """ComfyUI 根/custom_nodes/路径/在线节点表摘要（只读）。"""
        try:
            status = self._comfy_runtime_status(bool(refresh))
            return json.dumps({"ok": True, **self._public_comfy_status(status)}, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "运行体检失败: %s" % str(e)[:200]}, ensure_ascii=False)

    def comfy_history(self, max_items=10):
        """最近运行历史：只读 GET /history，把输出映射回资源库；不提交任务、不执行节点。"""
        try:
            import comfy_history
            url = (self.cfg or {}).get("comfyui_url") or "http://127.0.0.1:8188"
            fetched = comfy_history.fetch(url, max_items, timeout=3.0)
            output_dir = comfy_history.output_dir_for(self.cfg or {})
            if not fetched.get("ok"):
                return {"ok": False, "reachable": False, "url": fetched.get("url") or "",
                        "output_dir": output_dir, "runs": [], "totals": {},
                        "msg": "ComfyUI 未连接：%s" % (fetched.get("error") or "未知原因"),
                        "warnings": []}
            try:
                media_rows = self._media_lib().media_path_rows()
            except Exception:
                media_rows = []
            result = comfy_history.parse(fetched.get("data"), output_dir, media_rows, max_items)
            result["reachable"] = True
            result["url"] = fetched.get("url") or ""
            result["output_dir"] = output_dir
            return result
        except Exception as e:
            return {"ok": False, "reachable": False, "url": "", "output_dir": "",
                    "runs": [], "totals": {}, "warnings": [],
                    "msg": "读取 ComfyUI 历史失败: %s" % str(e)[:200]}

    def comfy_status(self):
        """队列与设备状态：只读 GET /queue + /system_stats；不取消、不清队列、不重试。"""
        try:
            import comfy_status
            url = (self.cfg or {}).get("comfyui_url") or "http://127.0.0.1:8188"
            result = comfy_status.fetch(url, timeout=3.0)
            if not result.get("reachable"):
                errors = result.get("errors") or {}
                reason = errors.get("queue") or errors.get("stats") or errors.get("url") or "未知原因"
                result["msg"] = "ComfyUI 未连接：%s" % reason
            else:
                result["msg"] = ""
            return result
        except Exception as e:
            return {"ok": False, "reachable": False, "url": "", "msg": "读取 ComfyUI 状态失败: %s"
                    % str(e)[:200], "queue": {}, "stats": {}, "errors": {}, "warnings": []}

    def workflow_runtime_check(self, path, refresh=False):
        """工作流运行前体检：模型 + 自定义节点 + 路径；不执行工作流/节点代码。"""
        import time
        try:
            import comfy_runtime
            import model_deps
            raw = json.loads(self.analyze_workflow(path))
            if not raw.get("ok"):
                return json.dumps(raw, ensure_ascii=False)
            status = self._comfy_runtime_status(bool(refresh))
            node_check = comfy_runtime.check_workflow(raw.get("nodes") or [], status)
            environment = comfy_runtime.node_environment(
                self.cfg, raw.get("nodes") or [], status=status)
            refs = raw.get("models") or []
            matches = model_deps.match_refs(self._model_index(False), refs)
            counts = {"total": len(matches), "local": 0, "exact": 0, "candidate": 0, "ambiguous": 0}
            for m in matches:
                if m.get("ambiguous"):
                    counts["ambiguous"] += 1
                elif m.get("local"):
                    counts["local"] += 1
                elif m.get("match") == "exact":
                    counts["exact"] += 1
                else:
                    counts["candidate"] += 1
            out = {
                "ok": True,
                "workflow": {"file": raw.get("file") or os.path.basename(str(path)),
                             "path": raw.get("source_path") or str(path),
                             "node_count": raw.get("node_count") or 0},
                "comfyui": self._public_comfy_status(status),
                "nodes": node_check,
                "environment": environment,
                "baseline": self._public_node_baseline(environment),
                "models": {**counts, "items": matches},
                "paths": {
                    "models_root": status.get("models_root") or "",
                    "exists": bool(status.get("models_root_exists")),
                    "writable": bool(status.get("models_root_writable")),
                    "type_dirs": status.get("type_dirs") or [],
                    "type_dirs_missing": status.get("type_dirs_missing") or [],
                },
                "warnings": list(status.get("warnings") or []),
                "checked_at": int(time.time()),
            }
            return json.dumps(out, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "运行体检失败: %s" % str(e)[:200]}, ensure_ascii=False)

    def node_environment(self, path="", refresh=False):
        """节点包环境诊断：版本/依赖声明/禁用/冲突/日志加载失败；只读，不安装。"""
        try:
            import comfy_runtime
            status = self._comfy_runtime_status(bool(refresh))
            nodes, workflow = [], None
            if str(path or "").strip():
                raw = json.loads(self.analyze_workflow(path))
                if not raw.get("ok"):
                    return json.dumps(raw, ensure_ascii=False)
                nodes = raw.get("nodes") or []
                workflow = {"file": raw.get("file") or os.path.basename(str(path)),
                            "path": raw.get("source_path") or str(path),
                            "node_count": raw.get("node_count") or 0}
            env = comfy_runtime.node_environment(self.cfg, nodes, status=status)
            baseline = self._public_node_baseline(env)
            return json.dumps({"ok": True, "workflow": workflow, "baseline": baseline,
                               "comfyui": self._public_comfy_status(status), **env},
                              ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "节点环境诊断失败: %s" % str(e)[:200]},
                              ensure_ascii=False)

    def _node_baseline_path(self):
        return os.path.join(config.APP_DIR, "node_packs_baseline.json")

    def _load_node_baseline(self):
        path = self._node_baseline_path()
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
        except FileNotFoundError:
            return None, ""
        except Exception as e:
            return None, "节点基线读取失败：%s" % str(e)[:160]
        if not isinstance(raw, dict) or not isinstance(raw.get("packs"), list):
            return None, "节点基线格式无效"
        return raw, ""

    def _public_node_baseline(self, env):
        import comfy_runtime
        baseline, warning = self._load_node_baseline()
        if not baseline:
            return {"configured": False, "saved_at": 0, "drift": None,
                    "warnings": [warning] if warning else []}
        packs = [p for p in (baseline.get("packs") or []) if isinstance(p, dict)]
        drift = comfy_runtime.pack_drift(env.get("packs") or [], packs,
                                         baseline.get("saved_at") or 0)
        return {"configured": True, "saved_at": int(baseline.get("saved_at") or 0),
                "comfy_root": str(baseline.get("comfy_root") or ""),
                "drift": drift, "warnings": [warning] if warning else []}

    def node_environment_baseline(self, action="diff", refresh=False):
        """节点包基线：save/clear 显式写/删基线文件；diff 只读。"""
        import comfy_runtime
        action = str(action or "diff").strip().lower()
        if action not in ("save", "clear", "diff"):
            return {"ok": False, "msg": "action 必须是 save|clear|diff"}
        path = self._node_baseline_path()
        if action == "clear":
            if not os.path.isfile(path):
                return {"ok": True, "cleared": False, "msg": "还没有节点基线"}
            try:
                os.remove(path)
            except OSError as e:
                return {"ok": False, "msg": "清除节点基线失败：%s" % str(e)[:160]}
            return {"ok": True, "cleared": True, "msg": "节点基线已清除"}
        try:
            status = self._comfy_runtime_status(bool(refresh))
            env = comfy_runtime.node_environment(self.cfg, [], status=status)
        except Exception as e:
            return {"ok": False, "msg": "读取节点环境失败：%s" % str(e)[:200]}
        if action == "save":
            packs = [p for p in (env.get("packs") or []) if isinstance(p, dict)]
            if not packs:
                return {"ok": False, "msg": "没有读到已安装节点包，未保存基线"}
            fields = ("name", "title", "repo", "version", "commit", "disabled",
                      "requirements_status")
            payload = {
                "version": 1, "saved_at": int(time.time()),
                "comfy_root": str((env.get("coverage") or {}).get("root") or ""),
                "packs": [{k: p.get(k) for k in fields} for p in packs],
            }
            try:
                saved = config._save_json_atomic(path, payload)
            except Exception as e:
                return {"ok": False, "msg": "保存节点基线失败：%s" % str(e)[:160]}
            if not saved:
                return {"ok": False, "msg": "保存节点基线失败"}
            return {"ok": True, "saved_at": payload["saved_at"], "count": len(packs),
                    "msg": "节点基线已保存"}
        return {"ok": True, "baseline": self._public_node_baseline(env),
                "comfyui": self._public_comfy_status(status),
                "summary": env.get("summary") or {}, "coverage": env.get("coverage") or {}}

    # ---------------- 模型使用画像（只读） ----------------
    def _analyzed_workflows_path(self):
        return os.path.join(config.APP_DIR, "analyzed_workflows.json")

    def _load_analyzed_workflows(self):
        cached = getattr(self, "_analyzed_workflows", None)
        if cached is not None:
            return list(cached)
        out, seen = [], set()
        try:
            with open(self._analyzed_workflows_path(), encoding="utf-8") as f:
                raw = json.load(f)
        except Exception:
            raw = []
        for item in raw if isinstance(raw, list) else []:
            path = str(item or "").strip()
            key = os.path.normcase(os.path.abspath(path)) if path else ""
            if not key or key in seen or not path.lower().endswith(".json"):
                continue
            seen.add(key)
            out.append(path)
            if len(out) >= 200:
                break
        self._analyzed_workflows = out
        return list(out)

    def _remember_workflow(self, path):
        path = str(path or "").strip()
        if not path.lower().endswith(".json"):
            return
        try:
            path = os.path.abspath(path)
            if not os.path.isfile(path):
                return
        except OSError:
            return
        history = self._load_analyzed_workflows()
        key = os.path.normcase(path)
        if any(os.path.normcase(item) == key for item in history):
            return
        history.insert(0, path)
        history = history[:200]
        self._analyzed_workflows = history
        self._workflow_usage_cache = None
        self._workflow_library_cache = None
        try:
            config._save_json_atomic(self._analyzed_workflows_path(), history)
        except Exception:
            pass

    def _workflow_usage_scan(self, refresh=False):
        import time
        import model_usage
        cache = getattr(self, "_workflow_usage_cache", None)
        if (not refresh and isinstance(cache, dict)
                and time.time() - float(cache.get("at") or 0) < 300):
            return cache.get("scan") or {}
        parse_cache = (cache or {}).get("parse") if isinstance(cache, dict) else {}
        try:
            scan = model_usage.scan_workflows(self.cfg, self._load_analyzed_workflows(),
                                             parse_cache if isinstance(parse_cache, dict) else None)
        except Exception as e:
            scan = {"items": [], "files": 0, "dirs": [], "truncated": False,
                    "warnings": ["工作流扫描失败：%s" % str(e)[:160]], "errors": [],
                    "history_count": 0, "cache": {}, "scanned_at": int(time.time())}
        self._workflow_usage_cache = {
            "at": time.time(),
            "scan": {k: v for k, v in scan.items() if k != "cache"},
            "parse": scan.get("cache") or {},
        }
        return self._workflow_usage_cache["scan"]

    def _media_usage_rows(self):
        try:
            import media_library
            lib = getattr(self, "media_lib", None)
            if lib is None:
                if not os.path.isfile(media_library.db_path()):
                    return {"items": [], "total": 0, "truncated": False, "no_meta": 0,
                            "ready": False, "error": ""}
                lib = self._media_lib()
            data = lib.dependency_rows(50000)
            try:
                stats = lib.stats()
            except Exception:
                stats = {}
            total = int(stats.get("total") or data.get("total") or 0)
            items = data.get("items") or []
            return {
                "items": items,
                "total": total,
                "truncated": bool(data.get("truncated")),
                "no_meta": int(stats.get("no_meta") or 0),
                "ready": bool(total or items),
                "error": "",
            }
        except Exception as e:
            return {"items": [], "total": 0, "truncated": False, "no_meta": 0,
                    "ready": False, "error": "资源库读取失败：%s" % str(e)[:160]}

    def _model_usage_data(self, refresh=False, sample_limit=3):
        import model_usage
        rows = list(getattr(self, "model_rows", []) or [])
        media = self._media_usage_rows()
        scan = self._workflow_usage_scan(bool(refresh))
        workflow_items = [row for row in (scan.get("items") or []) if not row.get("error")]
        coverage = {
            "models": len(rows),
            "media_ready": bool(media.get("ready")),
            "media_scanned": len(media.get("items") or []),
            "media_total": int(media.get("total") or 0),
            "media_truncated": bool(media.get("truncated")),
            "media_no_meta": int(media.get("no_meta") or 0),
            "workflows_scanned": len(workflow_items),
            "workflow_files": int(scan.get("files") or 0),
            "workflow_sources": list(scan.get("dirs") or []),
            "workflow_history": int(scan.get("history_count") or 0),
            "workflows_truncated": bool(scan.get("truncated")),
            "workflow_errors": list(scan.get("errors") or []),
            "workflow_warnings": list(scan.get("warnings") or []),
            "scanned_at": int(scan.get("scanned_at") or 0),
            "notes": [],
        }
        if media.get("error"):
            coverage["notes"].append(media["error"])
        for warning in coverage["workflow_warnings"]:
            coverage["notes"].append(warning)
        if not rows:
            coverage["notes"].append("模型库还没有扫描结果，请先在模型管理里扫描目录。")
        report = model_usage.build_report(
            rows, media.get("items") or [], workflow_items, coverage=coverage,
            roots=self._models_roots(), sample_limit=sample_limit)
        report["ok"] = True
        return report

    def model_usage_report(self, refresh=False):
        """模型 → 资源库/工作流引用总览；只读，不移动或删除文件。"""
        try:
            return json.dumps(self._model_usage_data(bool(refresh), 3), ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "使用画像生成失败: %s" % str(e)[:200]},
                              ensure_ascii=False)

    def model_usage_profile(self, path):
        """单个模型的引用样本（资源库/工作流各最多 50 条）。"""
        target = os.path.normcase(os.path.abspath(str(path or ""))) if path else ""
        if not target:
            return json.dumps({"ok": False, "msg": "模型路径为空"}, ensure_ascii=False)
        try:
            report = self._model_usage_data(False, 50)
            item = next((row for row in (report.get("items") or [])
                         if os.path.normcase(os.path.abspath(row.get("path") or "")) == target), None)
            if not item:
                return json.dumps({"ok": False, "msg": "模型不在当前扫描结果中，请先扫描模型库"},
                                  ensure_ascii=False)
            return json.dumps({
                "ok": True, "item": item,
                "media": (item.get("media_samples") or [])[:50],
                "workflows": (item.get("workflow_samples") or [])[:50],
                "coverage": report.get("coverage") or {},
            }, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "使用画像生成失败: %s" % str(e)[:200]},
                              ensure_ascii=False)

    def refresh_workflow_usage(self):
        """重新扫描标准工作流目录与分析历史；只更新缓存，不删除任何文件。"""
        try:
            scan = self._workflow_usage_scan(True)
            self._workflow_library_cache = None
            errors = list(scan.get("errors") or [])
            return json.dumps({
                "ok": True,
                "workflows_scanned": len([r for r in (scan.get("items") or []) if not r.get("error")]),
                "files": int(scan.get("files") or 0),
                "dirs": list(scan.get("dirs") or []),
                "history": int(scan.get("history_count") or 0),
                "truncated": bool(scan.get("truncated")),
                "errors": errors,
                "warnings": list(scan.get("warnings") or []),
                "scanned_at": int(scan.get("scanned_at") or 0),
            }, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "工作流扫描失败: %s" % str(e)[:200]},
                              ensure_ascii=False)

    def _workflow_library_data(self, refresh=False):
        """工作流库的只读底表：一次节点检查覆盖全部工作流，缓存 5 分钟。"""
        import time
        import collections
        import comfy_runtime
        import model_deps

        rows_obj = getattr(self, "model_rows", None)
        rows_now = rows_obj if isinstance(rows_obj, list) else []
        model_key = (id(rows_obj), len(rows_now),
                     tuple(os.path.normcase(os.path.abspath(r)) for r in self._models_roots()))
        cache = getattr(self, "_workflow_library_cache", None)
        now = time.time()
        if (not refresh and isinstance(cache, dict)
                and now - float(cache.get("at") or 0) < 300
                and cache.get("model_key") == model_key):
            return cache.get("data") or {}

        scan = self._workflow_usage_scan(bool(refresh))
        status = self._comfy_runtime_status(bool(refresh))
        rows = [row for row in (scan.get("items") or []) if isinstance(row, dict)]
        all_classes = sorted({str(cls) for row in rows
                              for cls in (row.get("node_types") or []) if cls})
        all_nodes = [{"type": cls} for cls in all_classes[:5000]]
        node_check = comfy_runtime.check_workflow(all_nodes, status)
        missing_by_class = {str(entry.get("class_type") or ""): entry
                            for entry in node_check.get("missing") or []}
        unknown_by_class = {str(entry.get("class_type") or ""): entry
                            for entry in node_check.get("unknown") or []}
        index = self._model_index(False)
        reachable = bool(status.get("reachable"))
        root_exists = bool(status.get("models_root_exists"))
        root_writable = bool(status.get("models_root_writable"))
        warnings = list(scan.get("warnings") or []) + list(status.get("warnings") or [])
        items = []

        for row in rows:
            error = str(row.get("error") or "")
            node_types = [str(cls) for cls in (row.get("node_types") or []) if cls]
            counts = collections.Counter(node_types)
            missing_nodes, unknown_nodes = [], []
            for cls, count in counts.items():
                entry = missing_by_class.get(cls)
                if entry:
                    missing_nodes.append({**entry, "count": count})
                entry = unknown_by_class.get(cls)
                if entry:
                    unknown_nodes.append({**entry, "count": count})
            matches = model_deps.match_refs(index, row.get("models") or [])
            model_counts = {"total": len(matches), "local": 0, "exact": 0,
                            "candidate": 0, "ambiguous": 0}
            missing_models = []
            for match in matches:
                if match.get("ambiguous"):
                    model_counts["ambiguous"] += 1
                elif match.get("local"):
                    model_counts["local"] += 1
                elif match.get("match") == "exact":
                    model_counts["exact"] += 1
                    missing_models.append({"name": match.get("name") or match.get("ref") or "",
                                           "match": "exact",
                                           "model_id": str(match.get("model_id") or ""),
                                           "version_id": str(match.get("version_id") or "")})
                else:
                    model_counts["candidate"] += 1
                    missing_models.append({"name": match.get("name") or match.get("ref") or "",
                                           "match": "candidate",
                                           "model_id": str(match.get("model_id") or ""),
                                           "version_id": str(match.get("version_id") or "")})
            blockers = []
            if model_counts["exact"]:
                blockers.append({"code": "exact_models", "count": model_counts["exact"],
                                 "label": "有 %d 个模型可按版本精确补齐" % model_counts["exact"]})
            if model_counts["candidate"]:
                blockers.append({"code": "missing_models", "count": model_counts["candidate"],
                                 "label": "有 %d 个模型需要选择版本或候选" % model_counts["candidate"]})
            if missing_nodes:
                blockers.append({"code": "missing_nodes", "count": len(missing_nodes),
                                 "label": "有 %d 类节点缺失" % len(missing_nodes)})
            if not reachable:
                blockers.append({"code": "comfyui_offline", "count": 1,
                                 "label": "ComfyUI 未连接，无法确认节点是否齐全"})
            if not root_exists:
                blockers.append({"code": "models_root_missing", "count": 1,
                                 "label": "没有找到可写的 models 根目录"})
            elif not root_writable:
                blockers.append({"code": "models_root_unwritable", "count": 1,
                                 "label": "models 根目录不可写"})
            if error:
                state = "error"
            elif blockers:
                state = "blocked"
            elif unknown_nodes:
                state = "unknown"
            else:
                state = "ready"
            search_text = " ".join([str(row.get("title") or ""), str(row.get("path") or "")]
                                   + [str(name) for name in (row.get("models") or [])]).casefold()
            items.append({
                "path": row.get("path") or "",
                "title": row.get("title") or os.path.basename(str(row.get("path") or "")),
                "source": row.get("source") or "",
                "mtime": int(row.get("mtime") or 0),
                "node_count": int(row.get("node_count") or 0),
                "models": {**model_counts, "missing": missing_models[:50],
                           "refs": [{"name": match.get("name") or match.get("ref") or "",
                                     "match": match.get("match") or "",
                                     "local": bool(match.get("local")),
                                     "model_id": str(match.get("model_id") or ""),
                                     "version_id": str(match.get("version_id") or "")}
                                    for match in matches[:50]]},
                "nodes": {"missing": missing_nodes[:20], "unknown": unknown_nodes[:20],
                          "unknown_total": len(unknown_nodes)},
                "status": state,
                "blockers": blockers,
                "error": error,
                "_search": search_text,
            })

        order = {"blocked": 0, "error": 1, "unknown": 2, "ready": 3}
        items.sort(key=lambda item: (order.get(item["status"], 9), -item["mtime"],
                                     item["title"].casefold()))
        summary = {
            "files": len(items),
            "ready": sum(1 for item in items if item["status"] == "ready"),
            "blocked": sum(1 for item in items if item["status"] == "blocked"),
            "unknown": sum(1 for item in items if item["status"] == "unknown"),
            "error": sum(1 for item in items if item["status"] == "error"),
            "truncated": bool(scan.get("truncated")),
            "dirs": list(scan.get("dirs") or []),
            "warnings": list(dict.fromkeys(warnings)),
            "errors": list(scan.get("errors") or []),
            "scanned_at": int(scan.get("scanned_at") or 0),
            "checked_at": int(now),
        }
        data = {
            "ok": True,
            "items": items,
            "summary": summary,
            "comfyui": {key: status.get(key) for key in ("root", "url", "reachable", "mode")},
            "warnings": list(dict.fromkeys(warnings)),
        }
        self._workflow_library_cache = {"at": now, "model_key": model_key, "data": data}
        return data

    def workflow_library(self, refresh=False, query="", status="", source="",
                         offset=0, limit=200):
        """工作流库：只读发现/筛选/就绪度；不执行、不下载、不写盘。"""
        try:
            data = self._workflow_library_data(bool(refresh))
            text = str(query or "").strip()[:100].casefold()
            want_status = str(status or "").strip().lower()
            want_source = str(source or "").strip().lower()
            try:
                start = max(0, int(offset or 0))
            except (TypeError, ValueError):
                start = 0
            try:
                page_size = max(1, min(500, int(limit or 200)))
            except (TypeError, ValueError):
                page_size = 200
            picked = []
            for item in data.get("items") or []:
                if want_status and item.get("status") != want_status:
                    continue
                if want_source and str(item.get("source") or "").lower() != want_source:
                    continue
                if text and text not in str(item.get("_search") or ""):
                    continue
                picked.append({key: value for key, value in item.items() if key != "_search"})
            return json.dumps({
                "ok": True,
                "items": picked[start:start + page_size],
                "total": len(picked),
                "summary": data.get("summary") or {},
                "comfyui": data.get("comfyui") or {},
                "warnings": data.get("warnings") or [],
            }, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "工作流库扫描失败: %s" % str(e)[:200],
                               "items": [], "total": 0, "summary": {},
                               "comfyui": {}, "warnings": []}, ensure_ascii=False)

    def workflow_variants(self, refresh=False):
        """只读结构变体：按忽略坐标/标题/参数值的节点图签名分组工作流。"""
        try:
            import workflow_variants
            scan = self._workflow_usage_scan(bool(refresh))
            rows = [row for row in (scan.get("items") or [])
                    if isinstance(row, dict) and not row.get("error")]
            cache = getattr(self, "_wf_variant_cache", None)
            if bool(refresh) or not isinstance(cache, dict):
                cache = {}
            result = workflow_variants.analyze(rows, cache)
            self._wf_variant_cache = result.pop("cache", {}) or {}
            warnings = list(result.get("warnings") or [])
            warnings.extend(scan.get("warnings") or [])
            if scan.get("truncated"):
                warnings.append("工作流库扫描已达上限，结构变体只覆盖已扫描的文件")
            result["warnings"] = warnings
            result["ok"] = True
            return result
        except Exception as e:
            return {"ok": False, "msg": "结构变体分析失败: %s" % str(e)[:200],
                    "groups": [], "totals": {}, "truncated": {}, "warnings": []}

    def workflow_lint(self, refresh=False):
        """只读工作流静态体检：重复 id、悬空连线、非法 slot、绝对路径、空提示词与孤立节点。"""
        try:
            import workflow_lint
            scan = self._workflow_usage_scan(bool(refresh))
            rows = [row for row in (scan.get("items") or []) if isinstance(row, dict)]
            cache = getattr(self, "_wf_lint_cache", None)
            if bool(refresh) or not isinstance(cache, dict):
                cache = {}
            result = workflow_lint.analyze(rows, cache)
            self._wf_lint_cache = result.pop("cache", {}) or {}
            warnings = list(result.get("warnings") or [])
            warnings.extend(scan.get("warnings") or [])
            if scan.get("truncated"):
                warnings.append("工作流库扫描已达上限，静态体检只覆盖已扫描的文件")
            result["warnings"] = warnings
            result["ok"] = True
            return result
        except Exception as e:
            return {"ok": False, "msg": "工作流静态体检失败: %s" % str(e)[:200],
                    "files": [], "errors": [], "totals": {}, "truncated": False,
                    "warnings": []}

    def _workflow_scan_row(self, path):
        target = os.path.normcase(os.path.abspath(str(path or ""))) if path else ""
        if not target:
            return None
        for row in self._workflow_usage_scan(False).get("items") or []:
            if not isinstance(row, dict) or row.get("error"):
                continue
            if os.path.normcase(os.path.abspath(str(row.get("path") or ""))) == target:
                return row
        return None

    def workflow_environment_lock(self, workflow_path):
        """导出工作流环境锁（只读）：模型名/节点 class/节点包 repo+commit；不含本机路径。"""
        try:
            import model_deps
            import workflow_env_lock
            row = self._workflow_scan_row(workflow_path)
            if not row:
                return json.dumps({"ok": False,
                                   "msg": "工作流不在当前扫描结果中，请刷新工作流库后重试"},
                                  ensure_ascii=False)
            status = self._comfy_runtime_status(False)
            index = self._model_index(False)
            matches = model_deps.match_refs(index, row.get("models") or [])
            lock = workflow_env_lock.build_lock(row, status, matches)
            name = os.path.splitext(os.path.basename(str(row.get("title") or row.get("path") or "")))[0]
            return json.dumps({"ok": True, "lock": lock,
                               "filename": (name or "workflow") + ".workflow.lock.json"},
                              ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "环境锁导出失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    def workflow_environment_diff(self, lock_json):
        """环境锁对比（只读）：只给节点包/模型/节点差异，不安装、不下载、不执行。"""
        try:
            import model_deps
            import workflow_env_lock
            checked = workflow_env_lock.validate_lock(lock_json)
            if not checked.get("ok"):
                return json.dumps(checked, ensure_ascii=False)
            status = self._comfy_runtime_status(False)
            index = self._model_index(False)
            out = workflow_env_lock.diff_lock(checked["lock"], status, index)
            out["warnings"] = list(dict.fromkeys(
                list(out.get("warnings") or []) + list(checked.get("warnings") or [])))
            return json.dumps(out, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "环境锁对比失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    # ---------------- 统一本地检索索引（模型/资源/工作流/下载/标签） ----------------
    def _local_search_path(self):
        import local_search
        return local_search.db_path(config.APP_DIR)

    def _local_search_signature(self):
        """源数据指纹：数量 + 修改时间摘要；不读文件内容，不计算哈希。"""
        try:
            rows = list(getattr(self, "model_rows", None) or [])
            model_sig = [len(rows), sum(int(row.get("mtime") or 0) for row in rows
                                        if isinstance(row, dict)) % 10**12,
                         sum(len(str(row.get("path") or "")) for row in rows
                             if isinstance(row, dict)) % 10**12]
            # 启动后 model_rows 要等一次扫描才填充；用持久化模型索引的计数/构建时间，
            # 避免“索引刚建好、重启就过期”。索引库不存在时仍回退内存行指纹。
            try:
                import model_index
                stats = model_index.stats(model_index.db_path(config.APP_DIR))
                count = int(stats.get("count") or 0)
                if stats.get("exists") and count > 0 and (not rows or count == len(rows)):
                    # 只取持久化计数；built_at 会随一次索引同步变化，放进来会让重启后误报过期。
                    model_sig = [count, 0, 0]
            except Exception:
                pass
        except Exception:
            model_sig = [0, 0, 0]
        media_sig = [0, 0]
        try:
            import media_library
            if os.path.isfile(media_library.db_path()):
                stats = self._media_lib().stats()
                media_sig = [int(stats.get("total") or 0),
                             int(self._media_lib().last_scan_at() or 0)]
        except Exception:
            pass
        # 工作流扫描时间只活在内存缓存里：把它写进指纹会让应用重启后刚建好的索引立刻“过期”。
        # 工作流文档仍会进入索引；新增/修改工作流由用户手动重建索引触发，不在重启时误报。
        wf_sig = 0
        dl_sig = [0, 0]
        try:
            history = self.dl.get_history() if getattr(self, "dl", None) else []
            dl_sig = [len(history), max([int(row.get("finished_at") or row.get("updated_at") or 0)
                                         for row in history] or [0])]
        except Exception:
            pass
        return "m%s|d%s|w%s|h%s" % (":".join(map(str, model_sig)), ":".join(map(str, media_sig)),
                                    wf_sig, ":".join(map(str, dl_sig)))

    def _local_search_state(self):
        state = getattr(self, "_search_index_state", None)
        if not isinstance(state, dict):
            state = {"running": False, "started_at": 0, "finished_at": 0,
                     "count": 0, "msg": "", "error": "", "signature": ""}
            self._search_index_state = state
        if getattr(self, "_search_index_lock", None) is None:
            self._search_index_lock = threading.Lock()
        return state

    def search_index_status(self):
        """索引是否存在/过期/构建中；只读元数据，不触发扫描。"""
        import local_search
        state = self._local_search_state()
        out = local_search.status(self._local_search_path(), self._local_search_signature())
        out.update({"path": self._local_search_path(),
                    "building": bool(state.get("running")),
                    "state": dict(state)})
        return out

    def _local_search_docs(self):
        """从当前已扫描数据构建文档；不联网、不遍历媒体文件、不执行工作流。"""
        docs = []
        tag_seen = set()
        model_source = list(getattr(self, "model_rows", None) or [])
        if not model_source:
            try:
                import model_index
                model_source = model_index.documents(model_index.db_path(config.APP_DIR))
            except Exception:
                model_source = []
        for row in model_source:
            if not isinstance(row, dict) or not row.get("path"):
                continue
            info = row.get("info") if isinstance(row.get("info"), dict) else {}
            if isinstance(row.get("tags"), str):
                tags = row.get("tags") or ""
            else:
                try:
                    import model_index
                    tags = model_index._tags(row)
                except Exception:
                    tags = ""
            words = info.get("trainedWords") or row.get("trainedWords") or []
            if isinstance(words, str):
                words = [words]
            words = " ".join(str(item.get("name") if isinstance(item, dict) else item)
                             for item in words if item)
            description = row.get("description") or info.get("description") or ""
            notes = row.get("notes") or info.get("notes") or ""
            prompt = " ".join(bit for bit in (words, description) if bit)
            docs.append({
                "kind": "models", "key": row["path"],
                "title": row.get("name") or row.get("civitai_name") or os.path.basename(row["path"]),
                "path": row["path"], "type": row.get("type") or info.get("type") or "",
                "base": row.get("base") or info.get("baseModel") or "",
                "author": row.get("author") or "", "tags": tags.replace(" ", "\x1f"),
                "prompt": prompt, "notes": notes,
                "model_id": row.get("modelId") or row.get("model_id") or "",
                "version_id": row.get("verId") or row.get("version_id") or "",
                "size": row.get("size") or 0, "mtime": row.get("mtime") or 0,
            })
            for tag in tags.split():
                token = tag.casefold()
                if token not in tag_seen:
                    tag_seen.add(token)
                    docs.append({"kind": "tags", "key": "model:" + token,
                                 "title": "#" + tag, "tags": tag, "mtime": row.get("mtime") or 0})
        try:
            import media_library
            if os.path.isfile(media_library.db_path()):
                lib = self._media_lib()
                for row in lib.search_documents(200000):
                    tags = str(row.get("tags") or "").replace(" | ", "\x1f")
                    docs.append({
                        "kind": "media", "key": str(row.get("path") or row.get("id")),
                        "title": row.get("filename") or os.path.basename(str(row.get("path") or "")),
                        "path": row.get("path") or "", "type": row.get("kind") or "",
                        "base": row.get("checkpoint") or "", "tags": tags,
                        "prompt": " ".join(bit for bit in (row.get("prompt"), row.get("negative"))
                                           if bit),
                        "notes": " ".join(bit for bit in (row.get("search_text"),
                                                         "已收藏" if row.get("starred") else "")
                                          if bit),
                        "size": row.get("size") or 0, "mtime": row.get("mtime") or 0,
                    })
                for tag in lib.list_tags() or []:
                    name = str(tag.get("name") or "")
                    if not name:
                        continue
                    token = name.casefold()
                    if token in tag_seen:
                        continue
                    tag_seen.add(token)
                    docs.append({"kind": "tags", "key": str(tag.get("id") or ("media:" + token)),
                                 "title": "#" + name, "tags": name,
                                 "mtime": 0})
        except Exception:
            pass
        try:
            scan = self._workflow_usage_scan(False)
            for row in scan.get("items") or []:
                if not isinstance(row, dict) or row.get("error"):
                    continue
                models = " ".join(str(item) for item in (row.get("models") or []))
                classes = " ".join(str(item) for item in (row.get("node_types") or []))
                docs.append({
                    "kind": "workflows", "key": row.get("path") or "",
                    "title": row.get("title") or os.path.basename(str(row.get("path") or "")),
                    "path": row.get("path") or "", "workflow": " ".join((classes, models)),
                    "mtime": row.get("mtime") or 0,
                })
        except Exception:
            pass
        try:
            history = self.dl.get_history() if getattr(self, "dl", None) else []
            for row in history:
                if not isinstance(row, dict):
                    continue
                status = str(row.get("status") or "")
                if status not in ("error", "canceled"):
                    continue
                path = row.get("file_path") or os.path.join(
                    str(row.get("dest_dir") or ""), str(row.get("filename") or ""))
                docs.append({
                    "kind": "downloads", "key": str(row.get("id") or path),
                    "title": row.get("filename") or os.path.basename(path),
                    "path": path, "type": status,
                    "error": row.get("error") or "", "notes": row.get("dest_dir") or "",
                    "model_id": row.get("model_id") or "", "version_id": row.get("version_id") or "",
                    "mtime": row.get("finished_at") or row.get("updated_at") or 0,
                })
        except Exception:
            pass
        return docs

    def search_index_rebuild(self, wait=False):
        """重建统一索引；默认后台执行，返回 started，不阻塞桥。"""
        state = self._local_search_state()
        if state.get("running"):
            return {"ok": True, "started": False, "msg": "索引正在重建", "state": dict(state)}
        signature = self._local_search_signature()
        state.update({"running": True, "started_at": int(time.time()), "finished_at": 0,
                      "count": 0, "msg": "正在收集本地文档…", "error": "",
                      "signature": signature})

        def work():
            try:
                import local_search
                docs = self._local_search_docs()
                # 工作流扫描可能刚写入 scanned_at；指纹必须在收集完文档后再取一次，
                # 否则刚建好的索引下一次状态检查就会被误判为过期。
                signature_now = self._local_search_signature()
                state["signature"] = signature_now
                state["msg"] = "正在写入离线索引…"
                out = local_search.rebuild(self._local_search_path(), docs, signature_now)
                state.update({"count": int(out.get("count") or 0),
                              "finished_at": int(time.time()),
                              "msg": "索引已更新：%d 条" % int(out.get("count") or 0),
                              "error": "" if out.get("ok") else str(out.get("msg") or "")})
            except Exception as exc:
                state.update({"finished_at": int(time.time()),
                              "msg": "索引重建失败", "error": str(exc)[:300]})
            finally:
                state["running"] = False

        if wait:
            work()
            return {"ok": not bool(state.get("error")), "started": True,
                    "msg": state.get("msg"), "state": dict(state)}
        threading.Thread(target=work, daemon=True).start()
        return {"ok": True, "started": True, "msg": "已开始重建本地检索索引"}

    def search_index_query(self, query="", kinds=None, limit=20, offset=0):
        """查询统一索引；返回 matched_fields 与 stale 标记，不联网。"""
        import local_search
        return local_search.search(self._local_search_path(), query, kinds,
                                   limit, offset, self._local_search_signature())

    @staticmethod
    def _search_tokens(text):
        return [token for token in str(text or "").casefold().split() if token]

    @staticmethod
    def _search_hit(haystack, tokens):
        return bool(tokens) and all(token in haystack for token in tokens)

    @staticmethod
    def _search_match(tokens, name="", path="", extra="", tag=""):
        """匹配来源只作展示标记；所有比较都是子串，不参与查询拼接。"""
        if Api._search_hit(str(name or "").casefold(), tokens):
            return "name"
        if Api._search_hit(str(path or "").casefold(), tokens):
            return "path"
        if Api._search_hit(str(tag or "").casefold(), tokens):
            return "tag"
        return "model"

    @staticmethod
    def _add_search_group(payload, kind, items, matched_total=None, offset=0, limit=20):
        total = len(items) if matched_total is None else int(matched_total or 0)
        if total or items:
            end = int(offset or 0) + len(items)
            payload["groups"].append({
                "kind": kind, "items": list(items), "total": total,
                "offset": int(offset or 0),
                "next_offset": end if end < total else None,
            })

    @staticmethod
    def _search_filter_match(row, filters):
        if not filters:
            return True
        info = row.get("info") if isinstance(row.get("info"), dict) else {}
        checks = {
            "type": str(row.get("type_filter") or row.get("type") or info.get("type") or ""),
            "base": str(row.get("base") or info.get("baseModel") or ""),
            "author": str(row.get("author") or ""),
        }
        for key, actual in checks.items():
            if filters.get(key) and filters[key].casefold() not in actual.casefold():
                return False
        if filters.get("tag"):
            values = info.get("tags") or row.get("trainedWords") or []
            if isinstance(values, str):
                values = [values]
            if not any(filters["tag"].casefold() in str(value).casefold() for value in values):
                return False
        return True

    def global_search(self, query="", kinds=None, limit=20, offset=0):
        """跨模型/资源库/工作流/下载/标签的只读检索；不打开文件、不联网。"""
        default_kinds = ("models", "media", "workflows", "downloads", "tags")
        raw_text = str(query or "").replace("\x00", " ")
        parsed = search_tools.parse(raw_text)
        text = (parsed["text"] or raw_text).strip()[:100]
        filters = parsed["filters"]
        if text and getattr(self, "recent_search_path", ""):
            try:
                recent_searches.record(self.recent_search_path, text)
            except OSError:
                pass
        tokens = self._search_tokens(text)
        if kinds in (None, ""):
            wanted = list(default_kinds)
        else:
            raw = (kinds.replace("，", ",").split(",") if isinstance(kinds, str)
                   else list(kinds) if isinstance(kinds, (list, tuple, set)) else [])
            chosen = {str(kind).strip().lower() for kind in raw}
            wanted = [kind for kind in default_kinds if kind in chosen]
        try:
            group_limit = max(1, min(100, int(limit or 20)))
            offset = max(0, int(offset or 0))
        except (TypeError, ValueError):
            group_limit, offset = 20, 0
        if filters.get("kind") and filters["kind"] in wanted and not kinds:
            wanted = [filters["kind"]]
        payload = {"ok": True, "query": text, "groups": [], "total": 0,
                   "truncated": False, "warnings": [], "checked_at": int(time.time())}
        if not text:
            payload["hint"] = "输入关键词，搜索模型、资源、工作流、下载记录与标签"
            return json.dumps(payload, ensure_ascii=False)
        if not wanted:
            payload["hint"] = "没有可搜索的类型"
            return json.dumps(payload, ensure_ascii=False)

        # 统一索引优先：同一份文档表覆盖模型/资源/工作流/下载/标签，结果可解释命中字段。
        # 索引缺失或过期时退回下方既有子串路径，并在 warnings 里明确说明，不伪装成实时结果。
        if text:
            try:
                sig = self._local_search_signature()
                import local_search
                index_status = local_search.status(self._local_search_path(), sig)
                payload["index"] = {"used": False, "exists": bool(index_status.get("exists")),
                                    "stale": bool(index_status.get("stale")),
                                    "built_at": int(index_status.get("built_at") or 0)}
                if index_status.get("exists") and not index_status.get("stale"):
                    groups, total_all, more = [], 0, False
                    group_meta = {
                        "models": ("model", "path", "model"),
                        "media": ("media", "path", "media"),
                        "workflows": ("workflow", "path", "workflow"),
                        "downloads": ("download", "id", "download"),
                        "tags": ("tag", "id", "tag"),
                    }
                    for kind in wanted:
                        found = local_search.search(self._local_search_path(), raw_text, [kind],
                                                    group_limit, offset, sig)
                        items = []
                        for row in found.get("results") or []:
                            action, id_field, default_match = group_meta.get(
                                kind, ("", "key", "fts"))
                            matched = row.get("matched_fields") or []
                            match = matched[0] if matched else default_match
                            bits = [row.get("type"), row.get("base"), row.get("author")]
                            subtitle = " · ".join(bit for bit in bits if bit)
                            if any(field in ("prompt", "notes", "workflow", "error")
                                   for field in matched):
                                subtitle = (subtitle + " ｜ " if subtitle else "") + row.get("snippet", "")
                            item = {
                                "id": row.get(id_field) or row.get("key") or "",
                                "title": row.get("title") or "(未命名)",
                                "subtitle": subtitle[:300],
                                "path": row.get("path") or "",
                                "match": match,
                                "matched_fields": matched,
                                "snippet": row.get("snippet") or "",
                                "action": action,
                            }
                            if kind == "downloads":
                                item["scope"] = "history"
                                item["status"] = row.get("type") or ""
                            items.append(item)
                        kind_total = int(found.get("total") or 0)
                        total_all += kind_total
                        if items:
                            groups.append({"kind": kind, "items": items, "total": kind_total,
                                           "next_offset": (offset + group_limit
                                                           if offset + group_limit < kind_total
                                                           else None)})
                            if offset + group_limit < kind_total:
                                more = True
                    payload["groups"] = groups
                    payload["total"] = sum(len(group["items"]) for group in groups)
                    payload["truncated"] = more
                    payload["index"] = {"used": True, "exists": True, "stale": False,
                                        "built_at": int(index_status.get("built_at") or 0),
                                        "matched": total_all}
                    return json.dumps(payload, ensure_ascii=False)
                if index_status.get("exists"):
                    payload["warnings"].append("本地检索索引已过期，当前结果来自逐项扫描；重建索引后可用字段解释")
            except Exception as exc:
                payload["warnings"].append("统一索引不可用，已退回逐项检索：%s" % str(exc)[:120])

        if "models" in wanted:
            try:
                found = []
                model_rows = list(getattr(self, "model_rows", None) or [])
                index_path = model_index.db_path(config.APP_DIR)
                index_stats = model_index.stats(index_path)
                indexed = bool(index_stats.get("exists")
                               and index_stats.get("count") == len(model_rows))
                indexed_total = None
                if indexed:
                    indexed_result = model_index.search(index_path, text, limit=group_limit, offset=offset)
                    if indexed_result.get("ok") and (indexed_result.get("rows")
                                                     or indexed_result.get("total")):
                        indexed_total = int(indexed_result.get("total") or 0)
                        found = [{
                            "id": row.get("path") or "",
                            "title": row.get("name") or row.get("civitai_name") or "",
                            "subtitle": " · ".join(
                                bit for bit in (row.get("type"), row.get("base"),
                                                row.get("author")) if bit)[:200],
                            "path": row.get("path") or "",
                            "match": "name" if str(text).casefold() in str(
                                row.get("name") or "").casefold() else "path",
                            "action": "model",
                        } for row in indexed_result.get("rows") or []]
                    else:
                        indexed = False
                for row in ([] if indexed else model_rows):
                    if not self._search_filter_match(row, filters):
                        continue
                    name = str(row.get("name") or "")
                    civitai_name = str(row.get("civitai_name") or "")
                    path = str(row.get("path") or "")
                    meta = " ".join(str(row.get(key) or "")
                                    for key in ("type", "base", "ver", "author"))
                    words = row.get("trainedWords") or []
                    if isinstance(words, (list, tuple)):
                        meta += " " + " ".join(str(word) for word in words)
                    haystack = " ".join((name, civitai_name, path, meta)).casefold()
                    if not self._search_hit(haystack, tokens):
                        continue
                    bits = [str(row.get("type") or ""), str(row.get("base") or "")]
                    if row.get("ver"):
                        bits.append("v%s" % row.get("ver"))
                    bits.append(str(row.get("author") or ""))
                    found.append({
                        "id": path,
                        "title": name or civitai_name or os.path.basename(path),
                        "subtitle": " · ".join(bit for bit in bits if bit)[:200],
                        "path": path,
                        "match": self._search_match(tokens, name + " " + civitai_name, path, meta),
                        "action": "model",
                    })
                if indexed and indexed_total is not None:
                    self._add_search_group(payload, "models", found[:group_limit],
                                           indexed_total, offset=offset, limit=group_limit)
                else:
                    self._add_search_group(payload, "models",
                                           found[offset:offset + group_limit],
                                           len(found), offset=offset, limit=group_limit)
            except Exception as e:
                payload["warnings"].append("模型库检索失败：%s" % str(e)[:120])

        media_ok = False
        try:
            import media_library
            media_ok = bool(media_library.db_path()) and os.path.isfile(media_library.db_path())
        except Exception:
            media_ok = False
        if not media_ok and ({"media", "tags"} & set(wanted)):
            payload["warnings"].append("资源库还没有索引；扫描一次资源库后即可参与检索")

        if "media" in wanted and media_ok:
            try:
                flt = {"q": text, "limit": group_limit, "offset": offset,
                       "sort": "time_desc", "root_ids": self._media_root_ids()}
                data = self._media_lib().list_items(flt) or {}
                found = []
                for item in data.get("items") or []:
                    filename = str(item.get("filename") or "")
                    path = str(item.get("path") or "")
                    tags_text = " ".join(str(tag.get("name") or "")
                                         for tag in (item.get("tags") or []))
                    meta = " ".join(str(item.get(key) or "")
                                    for key in ("checkpoint", "snippet", "sampler", "scheduler"))
                    kind_label = "视频" if item.get("kind") == "video" else "图片"
                    dims = ""
                    if item.get("width") and item.get("height"):
                        dims = "%s×%s" % (item.get("width"), item.get("height"))
                    found.append({
                        "id": item.get("id"),
                        "title": filename or os.path.basename(path),
                        "subtitle": " · ".join(bit for bit in (
                            "%s %s" % (kind_label, item.get("ext") or ""),
                            str(item.get("checkpoint") or ""), dims) if bit.strip())[:200],
                        "path": path,
                        "match": self._search_match(tokens, filename, path, meta, tags_text),
                        "action": "media",
                    })
                self._add_search_group(payload, "media", found, data.get("total"), offset=offset, limit=group_limit)
            except Exception as e:
                payload["warnings"].append("资源库检索失败：%s" % str(e)[:120])

        if "workflows" in wanted:
            try:
                scan = self._workflow_usage_scan(False)
                for warning in scan.get("warnings") or []:
                    if warning not in payload["warnings"]:
                        payload["warnings"].append(str(warning)[:200])
                found = []
                for row in scan.get("items") or []:
                    path = str(row.get("path") or "")
                    title = str(row.get("title") or os.path.basename(path))
                    model_names = []
                    for ref in row.get("models") or []:
                        if isinstance(ref, dict) and ref.get("name"):
                            model_names.append(str(ref["name"]))
                        elif isinstance(ref, str):
                            model_names.append(ref)
                    meta = " ".join(model_names)
                    haystack = " ".join((title, path, meta)).casefold()
                    if not self._search_hit(haystack, tokens):
                        continue
                    bits = ["分析历史" if row.get("source") == "history" else "工作流目录",
                            "%s 个节点" % int(row.get("node_count") or 0)]
                    if model_names:
                        bits.append("%d 个模型引用" % len(model_names))
                    if row.get("error"):
                        bits.append("解析失败")
                    found.append({
                        "id": path, "title": title,
                        "subtitle": " · ".join(bits),
                        "path": path,
                        "match": self._search_match(tokens, title, path, meta),
                        "action": "workflow",
                    })
                self._add_search_group(payload, "workflows", found[offset:offset + group_limit],
                                       len(found), offset=offset, limit=group_limit)
            except Exception as e:
                payload["warnings"].append("工作流检索失败：%s" % str(e)[:120])

        if "downloads" in wanted:
            try:
                labels = {"pending": "等待中", "downloading": "下载中", "retrying": "重试中",
                          "paused": "已暂停", "done": "已完成", "error": "失败",
                          "canceled": "已取消"}
                dl = getattr(self, "dl", None)
                tasks = list(self.get_tasks() or []) if dl is not None else []
                task_ids = {str(task.get("id")) for task in tasks}
                rows = []
                for task in tasks:
                    rows.append(("队列", task))
                if dl is not None:
                    for row in dl.get_history() or []:
                        if str(row.get("id")) not in task_ids:
                            rows.append(("历史", row))
                found = []
                for scope, row in rows:
                    filename = str(row.get("filename") or "")
                    model_name = str(row.get("modelName") or "")
                    version_name = str(row.get("versionName") or "")
                    dest_dir = str(row.get("dest_dir") or "")
                    file_path = str(row.get("file_path") or "")
                    if not file_path and dest_dir and filename:
                        file_path = os.path.join(dest_dir, filename)
                    meta = " ".join((model_name, version_name, str(row.get("error") or ""),
                                     str(row.get("url") or "")))
                    haystack = " ".join((filename, meta, dest_dir, file_path)).casefold()
                    if not self._search_hit(haystack, tokens):
                        continue
                    status = str(row.get("status") or "")
                    bits = [scope, labels.get(status, status)]
                    if model_name:
                        bits.append(model_name)
                    if version_name:
                        bits.append(version_name)
                    found.append({
                        "id": row.get("id"), "title": filename or "(未命名)",
                        "subtitle": " · ".join(bit for bit in bits if bit)[:200],
                        "path": file_path or dest_dir,
                        "dest_dir": dest_dir, "scope": "task" if scope == "队列" else "history",
                        "status": status,
                        "match": self._search_match(tokens, filename, dest_dir, meta),
                        "action": "download",
                    })
                self._add_search_group(payload, "downloads", found[offset:offset + group_limit],
                                       len(found), offset=offset, limit=group_limit)
            except Exception as e:
                payload["warnings"].append("下载记录检索失败：%s" % str(e)[:120])

        if "tags" in wanted and media_ok:
            try:
                found = []
                for tag in self._media_lib().list_tags() or []:
                    name = str(tag.get("name") or "")
                    if not self._search_hit(name.casefold(), tokens):
                        continue
                    found.append({
                        "id": tag.get("id"), "title": "#" + name,
                        "subtitle": "%s 项资源" % int(tag.get("count") or 0),
                        "path": "", "match": "tag", "action": "tag",
                    })
                self._add_search_group(payload, "tags", found[offset:offset + group_limit],
                                       len(found), offset=offset, limit=group_limit)
            except Exception as e:
                payload["warnings"].append("标签检索失败：%s" % str(e)[:120])

        budget = 100
        groups = []
        for group in payload["groups"]:
            items = group.get("items") or []
            take = items[:max(0, budget)]
            if len(take) < len(items) or len(take) < int(group.get("total") or 0):
                payload["truncated"] = True
            group["items"] = take
            budget -= len(take)
            if take:
                groups.append(group)
        payload["groups"] = groups
        payload["total"] = sum(len(group["items"]) for group in groups)
        return json.dumps(payload, ensure_ascii=False)

    def _saved_search_path(self):
        return getattr(self, "saved_search_path", "") or ""

    def saved_searches_list(self):
        path = self._saved_search_path()
        if not path:
            return {"ok": False, "msg": "保存的搜索未就绪", "items": []}
        try:
            return {"ok": True, "items": saved_searches.load(path)["items"]}
        except OSError as exc:
            return {"ok": False, "msg": str(exc)[:200], "items": []}

    def saved_search_save(self, name="", query="", kinds=""):
        path = self._saved_search_path()
        if not path:
            return {"ok": False, "msg": "保存的搜索未就绪"}
        try:
            item = saved_searches.add(path, name, query, kinds)
        except ValueError as exc:
            return {"ok": False, "msg": str(exc)[:120]}
        except OSError as exc:
            return {"ok": False, "msg": str(exc)[:200]}
        return {"ok": True, "item": item}

    def recent_searches_list(self):
        path = getattr(self, "recent_search_path", "")
        if not path:
            return {"ok": False, "msg": "最近搜索未就绪", "items": []}
        try:
            return {"ok": True, "items": recent_searches.load(path)}
        except OSError as exc:
            return {"ok": False, "msg": str(exc)[:200], "items": []}

    def recent_searches_clear(self):
        path = getattr(self, "recent_search_path", "")
        if not path:
            return {"ok": False, "msg": "最近搜索未就绪"}
        try:
            recent_searches.clear(path)
        except OSError as exc:
            return {"ok": False, "msg": str(exc)[:200]}
        return {"ok": True, "items": []}

    def saved_search_rename(self, entry_id="", name=""):
        path = self._saved_search_path()
        if not path:
            return {"ok": False, "msg": "保存的搜索未就绪"}
        try:
            row = saved_searches.rename(path, entry_id, name)
        except ValueError as exc:
            return {"ok": False, "msg": str(exc)[:120]}
        except OSError as exc:
            return {"ok": False, "msg": str(exc)[:200]}
        if row is None:
            return {"ok": False, "msg": "保存的搜索不存在"}
        return {"ok": True, "item": row}

    def saved_search_delete(self, entry_id=""):
        path = self._saved_search_path()
        if not path:
            return {"ok": False, "msg": "保存的搜索未就绪"}
        try:
            removed = saved_searches.remove(path, entry_id)
        except OSError as exc:
            return {"ok": False, "msg": str(exc)[:200]}
        return {"ok": True, "removed": removed}

    def resolve_model_dependencies(self, refs, refresh=False):
        """工作流/示例图/资源库里的模型引用 → 本地命中、精确 ID 或候选。

        只读本机数据，不联网；只有文件名时不替用户猜模型。返回 JSON 字符串与
        `workflow_model_matches` 保持同一风格，旧调用方无需改。
        """
        import model_deps
        data = refs
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except (TypeError, ValueError):
                data = [data]
        if not isinstance(data, list):
            return json.dumps({"ok": False, "msg": "refs 必须是数组"}, ensure_ascii=False)
        index = self._model_index(bool(refresh))
        items = model_deps.match_refs(index, data)
        return json.dumps({
            "ok": True, "count": len(items), "items": items,
            "library_ready": bool(getattr(self, "model_rows", None)),
            "indexed": len(index.get("entries") or []),
        }, ensure_ascii=False)

    def import_dependency_recipe(self, text):
        """导入依赖配方：只校验/归一化，不联网、不下载。"""
        import recipe as recipe_mod
        try:
            parsed = recipe_mod.parse_recipe(text)
            if not parsed.get("ok"):
                return json.dumps(parsed, ensure_ascii=False)
            rec = parsed["recipe"]
            return json.dumps({
                "ok": True, "recipe": rec, "refs": parsed.get("refs") or [],
                "warnings": parsed.get("warnings") or [],
                "json": json.dumps(rec, ensure_ascii=False, indent=2),
                "markdown": recipe_mod.to_markdown(rec, parsed.get("warnings") or []),
            }, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "导入配方失败: %s" % str(e)[:200]},
                              ensure_ascii=False)

    def export_dependency_recipe(self, refs, title="", source="", kind="refs", nodes=None):
        """把模型引用固化成 JSON/Markdown；不写盘、不联网、不含本机路径/密钥。"""
        import recipe as recipe_mod
        data = refs
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except (TypeError, ValueError):
                data = [data]
        if not isinstance(data, list):
            return json.dumps({"ok": False, "msg": "refs 必须是数组"}, ensure_ascii=False)
        try:
            rec, warnings = recipe_mod.build_recipe(
                data, title=title, source=source, kind=kind, nodes=nodes)
            json_name = recipe_mod.filename_for(rec, "json")
            return json.dumps({
                "ok": True, "recipe": rec,
                "json": json.dumps(rec, ensure_ascii=False, indent=2),
                "markdown": recipe_mod.to_markdown(rec, warnings),
                "json_filename": json_name,
                "md_filename": recipe_mod.filename_for(rec, "md"),
                "filename": json_name,
                "warnings": warnings,
            }, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "导出配方失败: %s" % str(e)[:200]},
                              ensure_ascii=False)

    def export_workflow_recipe(self, path, title=""):
        """工作流分析结果 → 配方（含节点类名）；模型引用只取分析出的文件名。"""
        try:
            raw = json.loads(self.analyze_workflow(path))
            if not raw.get("ok"):
                return json.dumps(raw, ensure_ascii=False)
            nodes = [{"class_type": n.get("type")} for n in (raw.get("nodes") or [])
                     if isinstance(n, dict) and n.get("type")]
            source = {"file": raw.get("file") or os.path.basename(str(path))}
            return self.export_dependency_recipe(
                raw.get("models") or [], title=title or (raw.get("file") or "工作流依赖"),
                source=source, kind="workflow", nodes=nodes)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "导出工作流配方失败: %s" % str(e)[:200]},
                              ensure_ascii=False)

    def _bundle_plan(self, bundle, refresh=False):
        """迁移包 → 本机可执行计划：只匹配/检查，不下载、不写盘。"""
        import comfy_runtime
        import model_deps
        import recipe as recipe_mod
        status = self._comfy_runtime_status(bool(refresh))
        recipe = (bundle or {}).get("recipe") or {}
        refs = recipe_mod.to_refs(recipe)
        matches = model_deps.match_refs(self._model_index(False), refs)
        for model, match in zip(recipe.get("models") or [], matches):
            if model.get("file_ids"):
                match["file_ids"] = list(model["file_ids"])
            if model.get("sha256"):
                match["sha256"] = model["sha256"]
            if model.get("type") and not match.get("type"):
                match["type"] = model["type"]
            if model.get("base_model") and not match.get("base"):
                match["base"] = model["base_model"]
        counts = {"total": len(matches), "local": 0, "exact": 0,
                  "candidate": 0, "ambiguous": 0}
        for match in matches:
            if match.get("ambiguous"):
                counts["ambiguous"] += 1
            elif match.get("local"):
                counts["local"] += 1
            elif match.get("match") == "exact":
                counts["exact"] += 1
            else:
                counts["candidate"] += 1
            if (not match.get("local") and not match.get("ambiguous")
                    and match.get("match") == "exact" and match.get("version_id")):
                match["can_download"] = True
                match["download"] = {
                    "model_id": str(match.get("model_id") or ""),
                    "version_id": str(match.get("version_id") or ""),
                    "file_ids": [str(x) for x in (match.get("file_ids") or [])],
                    "name": match.get("name") or "",
                }
        classes = [n.get("class_type") for n in (recipe.get("nodes") or [])
                   if isinstance(n, dict) and n.get("class_type")]
        workflow_nodes = [{"type": cls} for cls in classes]
        node_check = comfy_runtime.check_workflow(workflow_nodes, status)
        environment = comfy_runtime.node_environment(self.cfg, workflow_nodes, status=status)
        reachable = bool(status.get("reachable"))
        models_root = status.get("models_root") or ""
        root_exists = bool(status.get("models_root_exists"))
        root_writable = bool(status.get("models_root_writable"))
        blockers, actions = [], []
        if counts["exact"]:
            blockers.append({"code": "exact_models", "count": counts["exact"],
                             "action": "download_exact",
                             "label": "有 %d 个模型可按版本精确补齐" % counts["exact"]})
            actions.append({"id": "download_exact", "label": "补齐可确定模型",
                            "api": "download_model_dependencies"})
        if counts["candidate"]:
            blockers.append({"code": "missing_models", "count": counts["candidate"],
                             "action": "open_dependency_panel",
                             "label": "有 %d 个模型需要选择版本或候选" % counts["candidate"]})
        if counts["candidate"] or counts["ambiguous"]:
            actions.append({"id": "open_deps", "label": "检查候选/多份模型",
                            "api": "resolve_model_dependencies"})
        missing_nodes = node_check.get("missing") or []
        if missing_nodes:
            blockers.append({"code": "missing_nodes", "count": len(missing_nodes),
                             "action": "open_node_environment",
                             "label": "有 %d 类节点缺失" % len(missing_nodes)})
        if not reachable:
            blockers.append({"code": "comfyui_offline", "count": 1,
                             "action": "refresh_runtime",
                             "label": "ComfyUI 未连接，无法确认节点是否齐全"})
        if not root_exists:
            blockers.append({"code": "models_root_missing", "count": 1,
                             "action": "check_paths",
                             "label": "没有找到可写的 models 根目录"})
        elif not root_writable:
            blockers.append({"code": "models_root_unwritable", "count": 1,
                             "action": "check_paths",
                             "label": "models 根目录不可写"})
        if missing_nodes or not reachable or (environment.get("missing_packs") or []):
            actions.append({"id": "open_nodes", "label": "查看节点安装计划",
                            "api": "node_environment"})
        workflow_file = (bundle or {}).get("workflow_file")
        workflow_meta = {"file": ((bundle or {}).get("workflow") or {}).get("file") or "",
                         "node_count": int(((bundle or {}).get("workflow") or {}).get("node_count") or 0),
                         "has_file": bool(workflow_file)}
        if workflow_file:
            import workflow_bundle
            data = workflow_bundle.workflow_bytes(bundle)
            workflow_meta["encoding"] = workflow_file.get("encoding") or "text"
            workflow_meta["bytes"] = len(data or b"")
            actions.append({"id": "save_workflow", "label": "保存工作流文件",
                            "api": "restore_workflow_bundle"})
        return {
            "ready": not blockers,
            "models": {**counts, "items": matches},
            "nodes": {"mode": node_check.get("mode") or status.get("mode") or "unknown",
                      "required": len(classes),
                      "missing": missing_nodes,
                      "unknown": node_check.get("unknown") or [],
                      "unknown_total": int(node_check.get("unknown_total") or 0),
                      "ignored": node_check.get("ignored") or []},
            "environment": {
                "summary": environment.get("summary") or {},
                "coverage": environment.get("coverage") or {},
                "missing_packs": environment.get("missing_packs") or [],
                "conflicts": environment.get("conflicts") or [],
                "load_errors": environment.get("load_errors") or [],
            },
            "paths": {
                "comfy_root": status.get("root") or "",
                "models_root": models_root,
                "exists": root_exists,
                "writable": root_writable,
                "type_dirs": status.get("type_dirs") or [],
                "type_dirs_missing": status.get("type_dirs_missing") or [],
            },
            "comfyui": {"root": status.get("root") or "", "url": status.get("url") or "",
                        "reachable": reachable, "mode": status.get("mode") or "unknown"},
            "workflow": workflow_meta,
            "blockers": blockers,
            "actions": actions,
            "warnings": list(environment.get("warnings") or []),
        }

    def export_workflow_bundle(self, path, refresh=False):
        """工作流 → 迁移包（工作流本体 + 配方 + 节点计划）；不写盘、不联网、不含模型权重。"""
        import comfy_runtime
        import recipe as recipe_mod
        import workflow_bundle
        try:
            raw = json.loads(self.analyze_workflow(path))
            if not raw.get("ok"):
                return json.dumps(raw, ensure_ascii=False)
            status = self._comfy_runtime_status(bool(refresh))
            environment = comfy_runtime.node_environment(
                self.cfg, raw.get("nodes") or [], status=status)
            pack_by_class = {}
            for pack in environment.get("missing_packs") or []:
                for cls in pack.get("classes") or []:
                    pack_by_class.setdefault(cls, {"title": pack.get("title") or "",
                                                   "url": pack.get("repo") or ""})
            nodes = []
            for node in raw.get("nodes") or []:
                cls = node.get("type") if isinstance(node, dict) else ""
                if cls:
                    nodes.append({"class_type": cls, "pack": pack_by_class.get(cls)})
            file_name = os.path.basename(str(path)) or raw.get("file") or "workflow"
            title = os.path.splitext(file_name)[0] + " 迁移包"
            rec, warnings = recipe_mod.build_recipe(
                raw.get("models") or [], title=title,
                source={"file": file_name}, kind="workflow", nodes=nodes)
            payload, payload_warning = workflow_bundle.read_workflow_file(path)
            if payload_warning:
                warnings.append(payload_warning)
            bundle, more = workflow_bundle.build_bundle(
                {**raw, "file": file_name}, rec,
                workflow_bundle.node_plan_from_environment(environment),
                workflow_file=payload, title=title, warnings=warnings)
            warnings = list(more) + list(environment.get("warnings") or [])
            text = workflow_bundle.to_json(bundle)
            return json.dumps({
                "ok": True, "bundle": bundle, "json": text,
                "filename": workflow_bundle.filename_for(bundle),
                "warnings": warnings,
            }, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "导出迁移包失败: %s" % str(e)[:200]},
                              ensure_ascii=False)

    def workflow_prepare(self, path, refresh=False):
        """一键准备计划（只读）：分析 + 模型匹配 + 节点/环境/路径 + 配方。

        计划阶段不下载、不写盘、不执行；页面只按 actions 打开既有面板与确认链。
        """
        try:
            exported = json.loads(self.export_workflow_bundle(path, refresh))
            if not exported.get("ok"):
                return json.dumps(exported, ensure_ascii=False)
            bundle = exported.get("bundle") or {}
            plan = self._bundle_plan(bundle, refresh=refresh)
            paths = dict(plan.get("paths") or {})
            path_warnings = []
            if not paths.get("exists"):
                path_warnings.append("没有找到 models 根目录")
            elif not paths.get("writable"):
                path_warnings.append("models 根目录不可写，下载会失败")
            missing_dirs = list(paths.get("type_dirs_missing") or [])
            if missing_dirs:
                path_warnings.append("缺少类型目录：%s" % ", ".join(str(x) for x in missing_dirs[:8]))
            paths["ok"] = bool(paths.get("exists") and paths.get("writable"))
            paths["warnings"] = path_warnings
            actions = [a for a in (plan.get("actions") or [])
                       if isinstance(a, dict) and a.get("id") != "save_workflow"]
            actions.append({"id": "export_bundle", "label": "导出迁移包",
                            "api": "export_workflow_bundle"})
            actions.append({"id": "open_runtime", "label": "查看运行体检",
                            "api": "workflow_runtime_check"})
            warnings = list(dict.fromkeys(
                list(exported.get("warnings") or []) + list(plan.get("warnings") or []) +
                path_warnings))
            out = {
                "ok": True,
                "ready": bool(plan.get("ready")),
                "workflow": plan.get("workflow") or {},
                "models": plan.get("models") or {},
                "nodes": plan.get("nodes") or {},
                "environment": plan.get("environment") or {},
                "paths": paths,
                "recipe": bundle.get("recipe") or {},
                "blockers": plan.get("blockers") or [],
                "actions": actions,
                "comfyui": plan.get("comfyui") or {},
                "warnings": warnings,
                "checked_at": int(time.time()),
            }
            return json.dumps(out, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "准备计划生成失败: %s" % str(e)[:200]},
                              ensure_ascii=False)

    def inspect_workflow_bundle(self, text):
        """迁移包预览：只读解析 + 本机匹配；不下载、不写盘。"""
        import workflow_bundle
        try:
            parsed = workflow_bundle.parse_bundle(text)
            if not parsed.get("ok"):
                return json.dumps(parsed, ensure_ascii=False)
            plan = self._bundle_plan(parsed["bundle"])
            warnings = list(dict.fromkeys(list(parsed.get("warnings") or []) +
                                          list(plan.get("warnings") or [])))
            return json.dumps({"ok": True, "bundle": parsed["bundle"],
                               "plan": plan, "warnings": warnings}, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "迁移包预览失败: %s" % str(e)[:200]},
                              ensure_ascii=False)

    def restore_workflow_bundle(self, text, dest_dir="", confirm=False,
                                download_models=True, save_workflow=True):
        """确认后复原迁移包：只下载精确可补模型；工作流只写入已存在的目录且不覆盖。"""
        import workflow_bundle
        try:
            parsed = workflow_bundle.parse_bundle(text)
            if not parsed.get("ok"):
                return json.dumps(parsed, ensure_ascii=False)
            bundle = parsed["bundle"]
            plan = self._bundle_plan(bundle)
            confirmed = (confirm is True
                         or (isinstance(confirm, str) and confirm.strip().lower() in ("true", "1", "yes"))
                         or (isinstance(confirm, int) and not isinstance(confirm, bool) and confirm == 1))
            if not confirmed:
                return json.dumps({"ok": True, "need_confirm": True, "plan": plan,
                                   "msg": "确认后才会下载精确模型或写入工作流文件"}, ensure_ascii=False)
            errors = []
            downloads = {"ok": True, "skipped": True,
                         "msg": "未选择下载模型", "items": [], "task_ids": []}
            if download_models:
                items = [m["download"] for m in plan["models"]["items"]
                         if m.get("can_download") and m.get("download")]
                if items:
                    raw = self.download_model_dependencies(items)
                    downloads = json.loads(raw) if isinstance(raw, str) else raw
                    if not isinstance(downloads, dict):
                        downloads = {"ok": False, "msg": "下载链返回无效结果", "items": []}
                    if not downloads.get("ok"):
                        errors.append(downloads.get("msg") or "部分模型未能加入下载队列")
                else:
                    downloads = {"ok": True, "skipped": True,
                                 "msg": "没有可按版本精确补齐的模型", "items": [], "task_ids": []}
            workflow_result = {"ok": True, "saved": False, "skipped": True,
                               "msg": "未选择保存工作流文件"}
            workflow_file = bundle.get("workflow_file")
            if save_workflow and workflow_file:
                if not str(dest_dir or "").strip():
                    workflow_result = {"ok": True, "saved": False, "skipped": True,
                                       "msg": "未指定目标目录，工作流文件未写入"}
                else:
                    dest = os.path.abspath(str(dest_dir))
                    name = workflow_file.get("name") or "workflow.json"
                    if not os.path.isdir(dest):
                        workflow_result = {"ok": False, "saved": False,
                                           "msg": "目标目录不存在，未写入"}
                        errors.append(workflow_result["msg"])
                    else:
                        target = os.path.join(dest, name)
                        try:
                            if os.path.normcase(os.path.dirname(os.path.abspath(target))) != \
                                    os.path.normcase(dest):
                                raise ValueError("文件名越出目标目录")
                            data = workflow_bundle.workflow_bytes(bundle)
                            if data is None:
                                raise ValueError("工作流内容无效")
                            if os.path.exists(target):
                                workflow_result = {"ok": True, "saved": False,
                                                   "skipped": True, "path": target,
                                                   "msg": "同名文件已存在，未覆盖"}
                            else:
                                created = False
                                try:
                                    with open(target, "xb") as f:
                                        created = True
                                        f.write(data)
                                except FileExistsError:
                                    workflow_result = {"ok": True, "saved": False,
                                                       "skipped": True, "path": target,
                                                       "msg": "同名文件已存在，未覆盖"}
                                except Exception:
                                    if created and os.path.exists(target):
                                        try:
                                            os.unlink(target)
                                        except OSError:
                                            pass
                                    raise
                                else:
                                    workflow_result = {"ok": True, "saved": True, "path": target,
                                                       "msg": "工作流文件已保存"}
                        except Exception as e:
                            workflow_result = {"ok": False, "saved": False,
                                               "msg": "工作流保存失败: %s" % str(e)[:160]}
                            errors.append(workflow_result["msg"])
            return json.dumps({
                "ok": not errors, "need_confirm": False, "plan": plan,
                "downloads": downloads, "workflow_file": workflow_result,
                "errors": errors,
                "warnings": list(dict.fromkeys(list(parsed.get("warnings") or []) +
                                               list(plan.get("warnings") or []))),
            }, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "复原迁移包失败: %s" % str(e)[:200]},
                              ensure_ascii=False)

    def save_recipe_file(self, content, filename="", fmt="json"):
        """把配方/迁移包文本写到用户选定位置；先写临时文件再替换。"""
        try:
            kind = str(fmt or "").strip().lower()
            ext = "md" if kind in ("md", "markdown") else ("cftbundle" if kind in ("bundle", "cftbundle") else "json")
            text = str(content or "")
            if not text.strip():
                return {"ok": False, "msg": "内容为空"}
            limit = 32 * 1024 * 1024 if ext == "cftbundle" else 8 * 1024 * 1024
            if len(text.encode("utf-8")) > limit:
                return {"ok": False, "msg": "文件超过 %dMB，已拒绝保存" % (limit // (1024 * 1024))}
            if not webview.windows:
                return {"ok": False, "browser": True, "msg": "浏览器模式请使用下载按钮"}
            default = "cft-recipe." + ext if ext != "cftbundle" else "cft-workflow.cftbundle"
            base = os.path.basename(str(filename or "").replace("\\", "/")) or default
            base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", base).strip(" .") or default
            if not base.lower().endswith("." + ext):
                base = os.path.splitext(base)[0] + "." + ext
            label = ("Markdown (*.md)" if ext == "md" else
                     "CFT 迁移包 (*.cftbundle)" if ext == "cftbundle" else "JSON (*.json)")
            result = webview.windows[0].create_file_dialog(
                webview.SAVE_DIALOG, save_filename=base, file_types=(label,))
            if not result:
                return {"ok": False, "canceled": True, "msg": "已取消保存"}
            target = result[0] if isinstance(result, (list, tuple)) else result
            target = str(target or "")
            if not target:
                return {"ok": False, "canceled": True, "msg": "已取消保存"}
            if not target.lower().endswith("." + ext):
                target += "." + ext
            import tempfile
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(target)),
                                       prefix=".cft-recipe-", suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                    f.write(text)
                os.replace(tmp, target)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            return {"ok": True, "path": target,
                    "msg": "迁移包已保存" if ext == "cftbundle" else "配方已保存"}
        except Exception as e:
            return {"ok": False, "msg": "保存文件失败: %s" % str(e)[:200]}

    @staticmethod
    def _dependency_pages(raw):
        """扩展来源页 → 只保留 C 站 URL 与标题；去掉 query 里的 token/追踪参数。"""
        import re
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (TypeError, ValueError):
                return [], ["页面来源格式无效，已忽略"]
        if raw is None:
            return [], []
        if not isinstance(raw, list):
            return [], ["页面来源必须是数组，已忽略"]
        out, seen, warnings = [], set(), []
        allowed = {"civitai.com", "www.civitai.com", "civitai.red", "www.civitai.red"}
        for item in raw:
            if len(out) >= 50:
                warnings.append("来源页面超过 50 个，已截断")
                break
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            try:
                parsed = urllib.parse.urlsplit(url)
            except ValueError:
                continue
            if (parsed.scheme not in ("http", "https") or parsed.hostname not in allowed
                    or parsed.username or parsed.password):
                continue
            try:
                if parsed.port not in (None, 80, 443):
                    continue
            except ValueError:
                continue
            if not (re.match(r"^/(?:api/download/)?models/\d+(?:/|$)", parsed.path)
                    or re.match(r"^/images/\d+/?$", parsed.path)):
                continue
            query = urllib.parse.parse_qs(parsed.query)
            keep = []
            for key in ("modelVersionId", "fileId"):
                values = query.get(key) or []
                if len(values) == 1 and str(values[0]).isdigit() and int(values[0]) > 0:
                    keep.append(key + "=" + str(values[0]))
            clean = urllib.parse.urlunsplit((
                "https", parsed.netloc.lower(), parsed.path,
                "&".join(keep), ""))[:2000]
            key = clean.casefold()
            if key in seen:
                continue
            seen.add(key)
            title = re.sub(r"\s*\|\s*Civitai\s*$", "",
                           re.sub(r"^Civitai\s*\|\s*", "",
                                  str(item.get("title") or "").strip(), flags=re.I),
                           flags=re.I)[:200]
            out.append({"url": clean, "title": title})
        return out, warnings

    def set_pending_dependency_request(self, refs, source="extension", pages=None):
        """扩展页依赖 → 待处理请求；只登记模型引用与来源页，不解析、不下载。"""
        import recipe as recipe_mod
        data = refs
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except (TypeError, ValueError):
                data = []
        if not isinstance(data, list):
            return {"ok": False, "msg": "refs 必须是数组"}
        try:
            rec, warnings = recipe_mod.build_recipe(
                data, title="扩展页依赖", source={"kind": str(source or "extension")[:80]}, kind="refs")
        except Exception as e:
            return {"ok": False, "msg": "请求格式无效: %s" % str(e)[:160]}
        clean_pages, page_warnings = self._dependency_pages(pages)
        warnings = list(warnings) + list(page_warnings)
        picked = []
        for item in rec.get("models") or []:
            ref = {"name": item.get("name") or ""}
            if item.get("model_id"):
                ref["modelId"] = item["model_id"]
            if item.get("version_id"):
                ref["modelVersionId"] = item["version_id"]
            if item.get("type"):
                ref["type"] = item["type"]
            if item.get("base_model"):
                ref["baseModel"] = item["base_model"]
            if item.get("sha256"):
                ref["sha256"] = item["sha256"]
            if ref["name"] or ref["modelId"] or ref["modelVersionId"]:
                picked.append(ref)
        if not picked:
            return {"ok": False, "msg": "没有有效的模型引用"}
        if len(picked) > 200:
            picked = picked[:200]
            warnings = list(warnings) + ["引用超过 200 条，已截断"]
        now = time.time()
        self._pending_dep_request = {
            "refs": picked, "source": str(source or "extension")[:80],
            "pages": clean_pages, "received_at": int(now),
        }
        self._dep_req_rev = int(getattr(self, "_dep_req_rev", 0) or 0) + 1
        self._dep_req_at = now
        return {
            "ok": True, "count": len(picked), "refs": picked,
            "source": self._pending_dep_request["source"],
            "pages": clean_pages, "page_count": len(clean_pages),
            "rev": self._dep_req_rev, "warnings": warnings,
        }

    def get_pending_dependency_request(self):
        """最后一次扩展依赖请求；只读，不执行解析或下载。"""
        req = getattr(self, "_pending_dep_request", None)
        if not isinstance(req, dict) or not req.get("refs"):
            return {"ok": True, "refs": [], "source": "", "pages": [],
                    "received_at": 0, "rev": int(getattr(self, "_dep_req_rev", 0) or 0)}
        return {
            "ok": True, "refs": list(req.get("refs") or []),
            "source": req.get("source") or "",
            "pages": list(req.get("pages") or []),
            "received_at": int(req.get("received_at") or 0),
            "rev": int(getattr(self, "_dep_req_rev", 0) or 0),
        }

    def workflow_model_matches(self, refs):
        """工作流引用的模型名 → 本地模型库匹配（保留旧字段，追加 match/ids/search_query）。"""
        import model_deps
        data = refs
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except (TypeError, ValueError):
                data = [data]
        if not isinstance(data, list):
            data = []
        return json.dumps(model_deps.match_refs(self._model_index(), data), ensure_ascii=False)

    @staticmethod
    def _candidate_thumb(url, width=160):
        """Civitai 图片 URL → 指定宽度的缩略图 URL（同一 uuid，只改宽度变换段）。

        形如 .../<uuid>/original=true/1917130.jpeg → .../<uuid>/width=160,optimized=true/1917130.jpeg
        （实测 4.2 MB 原图 / 27 KB 缩略图）。不是 image.civitai.com、或没有变换段时返回空串，
        调用方退回原图 URL，绝不硬拼一个可能 404 的地址。"""
        text = str(url or "").strip()
        if not text or "image.civitai.com" not in text:
            return ""
        try:
            parts = text.split("?")[0].split("/")
            if len(parts) < 3 or "=" not in parts[-2]:
                return ""
            parts[-2] = "width=%d,optimized=true" % max(32, min(1024, int(width)))
            return "/".join(parts)
        except (TypeError, ValueError):
            return ""

    def search_model_candidates(self, query, limit=8, nsfw=False, types="", base_models="",
                                cursor="", sort=""):
        """文件名 → C 站候选（只读、裁剪字段）。候选只用于选择，不入队。"""
        import model_deps
        from civitai_api import DOWNLOADABLE_FILE_TYPES, normalize_file_type
        q = model_deps.search_query(query) or str(query or "").strip()
        if not q:
            return json.dumps({"ok": False, "msg": "搜索词为空", "items": []}, ensure_ascii=False)
        try:
            limit = max(1, min(20, int(limit or 8)))
        except (TypeError, ValueError):
            limit = 8
        params = {"query": q, "limit": limit}
        if str(nsfw).strip().lower() in ("1", "true", "yes", "on"):
            params["nsfw"] = "true"
        if str(types or "").strip():
            params["types"] = str(types).strip()
        if str(base_models or "").strip():
            params["baseModels"] = str(base_models).strip()
        if str(cursor or "").strip():
            params["cursor"] = str(cursor).strip()[:40]
        if str(sort or "").strip():
            params["sort"] = str(sort).strip()[:32]
        try:
            data = self.api._get("/models", params)
        except Exception as e:
            return json.dumps({"ok": False, "query": q, "items": [],
                               "msg": "搜索失败: %s" % str(e)[:200]}, ensure_ascii=False)
        items = []
        for model in (data.get("items") if isinstance(data, dict) else []) or []:
            if not isinstance(model, dict):
                continue
            versions = []
            for version in (model.get("modelVersions") or [])[:5]:
                if not isinstance(version, dict):
                    continue
                files = []
                for f in version.get("files") or []:
                    if not isinstance(f, dict):
                        continue
                    kind = normalize_file_type(f)
                    if kind not in DOWNLOADABLE_FILE_TYPES:
                        continue
                    hashes = f.get("hashes") if isinstance(f.get("hashes"), dict) else {}
                    files.append({
                        "id": f.get("id"), "name": str(f.get("name") or "")[:300],
                        "size_kb": round(float(f.get("sizeKB") or 0), 1),
                        "type": str(f.get("type") or ""), "primary": bool(f.get("primary")),
                        "sha256": str(hashes.get("SHA256") or "")[:64],
                    })
                images = []
                for image in version.get("images") or []:
                    if not isinstance(image, dict):
                        continue
                    if str(image.get("type") or "image").lower() != "image":
                        continue
                    url = str(image.get("url") or "")[:400]
                    if not url:
                        continue
                    images.append({
                        "url": url,
                        "thumb": self._candidate_thumb(url),
                        "nsfw_level": image.get("nsfwLevel"),
                        "width": image.get("width"),
                        "height": image.get("height"),
                    })
                    if len(images) >= 3:
                        break
                total_files = len(files)
                files.sort(key=lambda x: (not x["primary"], x["type"] not in ("Model", "Pruned Model", "Diffusion Model", "UNet")))
                files = files[:6]
                versions.append({
                    "id": version.get("id"), "name": str(version.get("name") or "")[:200],
                    "base_model": str(version.get("baseModel") or ""),
                    "published_at": version.get("publishedAt") or "",
                    "file_count": total_files, "files": files, "images": images,
                })
            creator = model.get("creator") if isinstance(model.get("creator"), dict) else {}
            stats = model.get("stats") if isinstance(model.get("stats"), dict) else {}
            items.append({
                "id": model.get("id"), "name": str(model.get("name") or "")[:300],
                "type": str(model.get("type") or ""), "nsfw": bool(model.get("nsfw")),
                "creator": str(creator.get("username") or "")[:100],
                "base_models": [str(x)[:80] for x in (model.get("baseModels") or [])[:8]],
                "stats": {"downloads": stats.get("downloadCount"),
                          "thumbs_up": stats.get("thumbsUpCount")},
                "versions": versions,
            })
        meta = data.get("metadata") if isinstance(data, dict) and isinstance(data.get("metadata"), dict) else {}
        next_cursor = meta.get("nextCursor")
        return json.dumps({"ok": True, "query": q, "total": meta.get("totalItems"),
                           "next_cursor": "" if next_cursor in (None, "") else str(next_cursor)[:40],
                           "items": items}, ensure_ascii=False)

    @staticmethod
    def _preflight_file_size(f):
        """Civitai 文件体积 → (bytes, known)；只认 size/sizeKB，缺失不猜。"""
        for key, factor in (("size", 1), ("sizeKB", 1024), ("size_kb", 1024)):
            raw = (f or {}).get(key)
            if raw in (None, ""):
                continue
            try:
                return max(0, int(float(raw) * factor)), True
            except (TypeError, ValueError, OverflowError):
                continue
        return 0, False

    @staticmethod
    def _preflight_volume(path):
        """目标路径最近存在祖先所在卷与剩余空间；不创建目录。"""
        probe = os.path.abspath(str(path or ""))
        while probe and not os.path.exists(probe):
            parent = os.path.dirname(probe)
            if parent == probe:
                break
            probe = parent
        if not probe or not os.path.exists(probe):
            return "", None, "找不到目标目录或可用祖先"
        try:
            free = int(shutil.disk_usage(probe).free)
        except OSError as e:
            return "", None, "无法读取剩余空间：%s" % str(e)[:120]
        volume = os.path.splitdrive(probe)[0] or os.path.abspath(os.sep)
        return volume, free, ""

    def _preflight_dest(self, model_obj, version, f, base_name, dest_subdir):
        """预检落点：与 _enqueue_one 同口径，但不创建目录、不登记令牌。"""
        target, target_err = self._download_target_state()
        if target_err:
            return "", "", "target", "target", target_err + "（下载不会开始）"
        routed, reason, source = self._route_dest_dir(
            model_obj, version, f, base_name, create=False)
        if routed:
            return routed, reason, source, "routed", ""
        subdir = str(dest_subdir or "").strip()
        if subdir:
            try:
                return (self._safe_archive_path(self._archive_root(), subdir),
                        "归档子目录", "subdir", "subdir", "")
            except Exception as e:
                return "", "", "", "", "归档子目录非法：%s" % str(e)[:160]
        if target:
            return target, "已设置下载目标文件夹，按目标落盘（未分流）", "target", "target", ""
        base = str(self.cfg.get("download_dir") or "").strip()
        if not base:
            return "", "", "", "", "没有配置下载目录"
        return base, "全局下载目录", "global", "global", ""

    @staticmethod
    def _preflight_dest_error(path):
        """只证明「最近存在的祖先可写」；不创建任何目录。"""
        if not path:
            return "没有可用落点目录"
        probe = os.path.abspath(str(path))
        while probe and not os.path.exists(probe):
            parent = os.path.dirname(probe)
            if parent == probe:
                break
            probe = parent
        if not probe or not os.path.exists(probe):
            return "找不到目标目录或其父目录"
        if not os.path.isdir(probe):
            return "目标路径的上级不是目录"
        if not os.access(probe, os.W_OK):
            return "目标目录不可写"
        return ""

    @staticmethod
    def _path_utf16_len(path):
        """Windows 路径上限按 UTF-16 单元计；中文占 1、emoji 占 2，不能用 len() 糊弄。"""
        try:
            return len(str(path or "").encode("utf-16-le")) // 2
        except Exception:
            return len(str(path or ""))

    def _download_longest_path(self, dest, filename):
        """权重与已知侧车里最长的那个路径（最长的不一定是权重本身）。"""
        import model_manager
        name = str(filename or "")
        stem = os.path.splitext(name)[0]
        paths = [os.path.join(dest, name)]
        for suffix in model_manager._SIDE_EXTS:
            if stem:
                paths.append(os.path.join(dest, stem + suffix))
        if stem:
            # 摊平后最重的帧就是 `<主干>_image_01.jpg`（与权重同窝，不再叠一层 .images 目录）。
            # 老形状更长（`.images` + 分隔符），但新落盘按新形状算——预检报的是「这次会不会塞不下」。
            paths.append(os.path.join(dest, stem + "_image_01.jpg"))
            paths.append(os.path.join(dest, stem + "_video_01.mp4"))
        return max(paths, key=self._path_utf16_len)

    def _download_placement_check(self, dest, filename, size_bytes=0, size_known=False, for_direct=False):
        """入队前的落点检查：可写、空间、最长路径、模型/ComfyUI 可见性。

        返回 (blockers, warnings)。blockers 非空时不入队；未知空间/未知体积只警告。
        for_direct=True 时跳过模型侧车路径与模型目录可见性提示（直链文件不一定是模型）。
        """
        blockers, warnings = [], []
        dest = str(dest or "").strip()
        filename = str(filename or "").strip()
        if not dest:
            return ["没有可用的下载落点（下载目录/目标文件夹/分流目录均为空）"], warnings
        err = self._preflight_dest_error(dest)
        if err:
            blockers.append(err)
        volume, free, volume_err = self._preflight_volume(dest)
        if size_known and int(size_bytes or 0) > 0:
            want = int(size_bytes)
            reserve = max(64 * 1024 * 1024, int(want * 0.10))
            if free is None:
                warnings.append("无法读取剩余空间，下载能否完成未知：%s" % (volume_err or volume or dest))
            elif int(free) < want + reserve:
                blockers.append("磁盘空间不足：%s 剩余 %s，本次约需 %s（含 10%%/64MB 余量）"
                                % (volume or os.path.splitdrive(dest)[0] or dest,
                                   self._fmt_bytes(int(free)),
                                   self._fmt_bytes(want + reserve)))
        if filename:
            try:
                longest = (os.path.join(dest, filename) if for_direct
                           else self._download_longest_path(dest, filename))
                units = self._path_utf16_len(longest)
                if units > 259:
                    blockers.append("落点路径过长：含侧车最长 %d 字符，超过 259；"
                                    "请换更短的目录或缩短文件名" % units)
            except Exception:
                pass
        if not for_direct:
            try:
                roots = [os.path.abspath(r) for r in (self._models_roots() or []) if r]
                visible = any(path_util.is_within(r, dest) for r in roots)
                if not visible:
                    warnings.append("落点不在模型管理/ComfyUI 目录内，下载后模型列表和 ComfyUI 可能看不到；"
                                    "可把目录加入模型目录，或启用按类型自动分流")
            except Exception:
                pass
        return blockers, warnings

    def _download_batch_space_check(self, files, dest):
        """多文件版本在父级按总大小做一次空间预算，避免逐个下到一半才失败。"""
        total = 0
        known = 0
        for f in files or []:
            size, has = self._preflight_file_size(f)
            if has:
                total += size
                known += 1
        if not known:
            return [], []
        volume, free, err = self._preflight_volume(dest)
        reserve = max(64 * 1024 * 1024, int(total * 0.10))
        if free is None:
            return [], ["无法读取剩余空间，多文件总大小 %s 能否放下未知：%s"
                        % (self._fmt_bytes(total), err or dest)]
        if int(free) < total + reserve:
            return ["多文件版本总大小约 %s，%s 剩余 %s（含余量），空间不足，整批未入队"
                    % (self._fmt_bytes(total),
                       volume or os.path.splitdrive(dest)[0] or dest,
                       self._fmt_bytes(int(free)))], []
        if known < len(files or []):
            return [], ["部分文件体积未知，空间预算按已知的 %d/%d 个文件计算"
                        % (known, len(files or []))]
        return [], []

    def download_preflight(self, items, dest_subdir=""):
        """依赖下载前的只读账本：体积、落点、跳过与按卷空间；不建任务/目录。"""
        data = items
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except (TypeError, ValueError):
                return json.dumps({"ok": False, "msg": "items 必须是 JSON 数组",
                                   "items": [], "totals": {}, "blockers": [],
                                   "warnings": []}, ensure_ascii=False)
        if not isinstance(data, list) or not data:
            return json.dumps({"ok": False, "msg": "items 必须是非空数组",
                               "items": [], "totals": {}, "blockers": [],
                               "warnings": []}, ensure_ascii=False)
        if len(data) > 50:
            return json.dumps({"ok": False, "msg": "单次最多预检 50 项依赖",
                               "items": [], "totals": {}, "blockers": [],
                               "warnings": []}, ensure_ascii=False)

        results, rejected, warnings = [], [], []
        volumes = {}
        seen = set()
        for raw in data:
            if not isinstance(raw, dict):
                if len(rejected) < 20:
                    rejected.append({"item": raw, "reason": "不是对象"})
                continue
            mid = str(raw.get("model_id") or raw.get("modelId") or "").strip()
            vid = str(raw.get("version_id") or raw.get("versionId") or "").strip()
            raw_ids = raw.get("file_ids") or raw.get("fileIds") or []
            if not isinstance(raw_ids, list):
                raw_ids = [raw_ids]
            file_ids = []
            for fid in raw_ids:
                text = str(fid).strip()
                if text.isdigit() and text not in file_ids:
                    file_ids.append(text)
            key = (mid, vid, tuple(file_ids))
            if key in seen:
                continue
            seen.add(key)
            if not vid:
                results.append({"model_id": mid, "version_id": "", "file_id": "",
                                "ok": False, "msg": "缺少 version_id；预检不猜版本"})
                continue
            try:
                version = self.api.get_model_version(vid)
                vid = str(version.get("id") or vid)
                mid = str(version.get("modelId") or mid)
                if not mid:
                    raise ValueError("版本没有 modelId，无法确定下载地址")
                files = [f for f in (version.get("files") or []) if isinstance(f, dict)]
                by_id = {str(f.get("id")): f for f in files if f.get("id") is not None}
                chosen = []
                for fid in file_ids:
                    f = by_id.get(fid)
                    if f is None:
                        results.append({"model_id": mid, "version_id": vid, "file_id": fid,
                                        "ok": False, "msg": "该文件不属于这个版本"})
                    else:
                        chosen.append(f)
                if file_ids and not chosen:
                    continue
                if not file_ids:
                    try:
                        chosen = [self.api.pick_file(version)[0]]
                        warnings.append("某项未指定 file_ids，预检按主文件估算；实际入队可能按设置选择多个文件")
                    except Exception as e:
                        results.append({"model_id": mid, "version_id": vid, "file_id": "",
                                        "ok": False, "msg": "无法确定默认文件：%s" % str(e)[:160]})
                        continue
                model_obj = None
                try:
                    model_obj = self.api.get_model(mid)
                except Exception:
                    pass
                for f in chosen:
                    try:
                        filename, base_name, _ext = self._download_filename(version, f, model_obj)
                    except Exception as e:
                        results.append({"model_id": mid, "version_id": vid,
                                        "file_id": str(f.get("id") or ""),
                                        "ok": False, "msg": "文件名决策失败：%s" % str(e)[:160]})
                        continue
                    dest_dir, dest_reason, route_source, dest_kind, dest_error = \
                        self._preflight_dest(model_obj, version, f, base_name, dest_subdir)
                    if not dest_error:
                        dest_error = self._preflight_dest_error(dest_dir)
                    if dest_error:
                        results.append({"model_id": mid, "version_id": vid,
                                        "file_id": str(f.get("id") or ""),
                                        "name": filename, "ok": False, "msg": dest_error})
                        continue
                    longest = self._download_longest_path(dest_dir, filename)
                    units = self._path_utf16_len(longest)
                    if units > 259:
                        results.append({"model_id": mid, "version_id": vid,
                                        "file_id": str(f.get("id") or ""),
                                        "name": filename, "ok": False,
                                        "msg": "落点路径过长：含侧车最长 %d 字符，超过 259；"
                                               "请换更短的目录或缩短文件名" % units})
                        continue
                    dest_path = os.path.join(dest_dir, filename)
                    hashes = f.get("hashes") or {}
                    sha = str(hashes.get("SHA256") or hashes.get("sha256") or "")
                    skip, skip_reason = False, ""
                    try:
                        if dest_dir and os.path.exists(dest_path):
                            skip, skip_reason = True, "目标文件已存在"
                        else:
                            dup = self._dup_in_queue(vid, sha, filename, dest_dir)
                            if dup:
                                skip = True
                                skip_reason = "已在下载队列（%s）" % getattr(dup, "status", "")
                    except Exception:
                        pass
                    size, size_known = self._preflight_file_size(f)
                    volume, free, free_error = self._preflight_volume(dest_dir)
                    enough = None
                    if not skip and size_known and free is not None:
                        enough = free >= size
                    item = {
                        "model_id": mid, "version_id": vid, "file_id": str(f.get("id") or ""),
                        "name": filename, "size": size, "size_known": size_known,
                        "dest_dir": dest_dir, "dest_path": dest_path,
                        "skip": skip, "skip_reason": skip_reason,
                        "volume": volume, "free": free, "enough": enough,
                        "route_source": route_source, "dest_kind": dest_kind,
                        "reason": dest_reason, "ok": True,
                    }
                    if free_error:
                        item["free_error"] = free_error
                        warnings.append(free_error)
                    results.append(item)
                    if not skip:
                        bucket = volumes.setdefault(volume or "?", {
                            "volume": volume or "?", "free": free, "need": 0,
                            "unknown": 0, "enough": True})
                        if free is not None and (bucket.get("free") is None
                                                 or free < bucket["free"]):
                            bucket["free"] = free
                        if size_known:
                            bucket["need"] += size
                        else:
                            bucket["unknown"] += 1
            except Exception as e:
                results.append({"model_id": mid, "version_id": vid, "file_id": "",
                                "ok": False, "msg": str(e)[:200]})

        volume_rows = []
        blockers = []
        for bucket in volumes.values():
            if bucket.get("free") is None:
                bucket["enough"] = None          # 读不到空间不等于够用；界面必须显示未知
            else:
                bucket["enough"] = bucket["need"] <= bucket["free"]
            volume_rows.append(bucket)
            if bucket["enough"] is False:
                blockers.append({"code": "disk_space", "volume": bucket["volume"],
                                 "need": bucket["need"], "free": bucket["free"]})
        for item in results:
            if item.get("ok") and not item.get("size_known") and not item.get("skip"):
                warnings.append("有文件体积未知，磁盘预算只是已知部分的合计")
                break
        ok_items = [item for item in results if item.get("ok")]
        totals = {
            "items": len(results),
            "known_size": sum(int(item.get("size") or 0) for item in ok_items
                              if item.get("size_known") and not item.get("skip")),
            "unknown_size": sum(1 for item in ok_items
                                if not item.get("size_known") and not item.get("skip")),
            "skip": sum(1 for item in ok_items if item.get("skip")),
            "need_bytes": sum(int(item.get("size") or 0) for item in ok_items
                              if item.get("size_known") and not item.get("skip")),
            "volumes": sorted(volume_rows, key=lambda row: row.get("volume") or ""),
        }
        return json.dumps({
            "ok": True, "items": results, "totals": totals,
            "blockers": blockers, "warnings": list(dict.fromkeys(warnings)),
            "rejected": rejected, "checked_at": int(time.time()),
        }, ensure_ascii=False)

    @requires_civitai_key("json")
    def download_model_dependencies(self, items, dest_subdir=""):
        """显式依赖下载：只接受用户选中的 {model_id, version_id, file_ids}。

        复用 `_enqueue_one` 的分流、防重复、校验与收尾；不覆盖、不删旧版。
        """
        data = items
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except (TypeError, ValueError):
                data = []
        if not isinstance(data, list) or not data:
            return json.dumps({"ok": False, "msg": "items 必须是非空数组", "items": []},
                              ensure_ascii=False)
        if len(data) > 50:
            return json.dumps({"ok": False, "msg": "单次最多 50 项依赖", "items": []},
                              ensure_ascii=False)
        results, task_ids, seen = [], [], set()
        for raw in data:
            if not isinstance(raw, dict):
                continue
            mid = str(raw.get("model_id") or raw.get("modelId") or "").strip()
            vid = str(raw.get("version_id") or raw.get("versionId") or "").strip()
            raw_ids = raw.get("file_ids") or raw.get("fileIds") or []
            if not isinstance(raw_ids, list):
                raw_ids = [raw_ids]
            file_ids = []
            for fid in raw_ids:
                text = str(fid).strip()
                if text.isdigit() and text not in file_ids:
                    file_ids.append(text)
            key = (mid, vid, tuple(file_ids))
            if key in seen:
                continue
            seen.add(key)
            if not vid:
                results.append({"model_id": mid, "version_id": "", "ok": False,
                                "msg": "缺少 version_id；依赖补齐不猜测最新版，请先选择版本"})
                continue
            try:
                version = self.api.get_model_version(vid)
                vid = str(version.get("id") or vid)
                mid = str(version.get("modelId") or mid)
                if not mid:
                    raise ValueError("版本没有 modelId，无法构造下载地址")
                url = self._site_url(mid, vid)
                files = [f for f in (version.get("files") or []) if isinstance(f, dict)]
                by_id = {str(f.get("id")): f for f in files if f.get("id") is not None}
                chosen = []
                for fid in file_ids:
                    f = by_id.get(fid)
                    if f is None:
                        results.append({"model_id": mid, "version_id": vid, "file_id": fid,
                                        "ok": False, "msg": "该文件不属于这个版本"})
                        continue
                    chosen.append(f)
                if file_ids and not chosen:
                    continue
                if not file_ids:
                    chosen = [None]
                for f in chosen:
                    item = self._enqueue_one(
                        url, dest_subdir=str(dest_subdir or ""), skip_if_exists=True,
                        _version=version, _file=f, _model_id=mid)
                    if isinstance(item, dict) and isinstance(item.get("items"), list):
                        for sub in item["items"]:
                            if isinstance(sub, dict):
                                sub.setdefault("model_id", mid)
                                sub.setdefault("version_id", vid)
                                if f is not None:
                                    sub.setdefault("file_id", f.get("id"))
                                results.append(sub)
                                if sub.get("task_id"):
                                    task_ids.append(sub["task_id"])
                        continue
                    if isinstance(item, dict):
                        item.setdefault("model_id", mid)
                        item.setdefault("version_id", vid)
                        if f is not None:
                            item.setdefault("file_id", f.get("id"))
                        results.append(item)
                        if item.get("task_id"):
                            task_ids.append(item["task_id"])
            except Exception as e:
                results.append({"model_id": mid, "version_id": vid, "ok": False,
                                "msg": str(e)[:300]})
        ok = bool(results) and all(r.get("ok") or r.get("skipped") for r in results)
        return json.dumps({"ok": ok, "items": results, "task_ids": task_ids,
                           "count": len(results)}, ensure_ascii=False)

    def library_dependency_report(self, limit_items=10000, refresh=False):
        """全库依赖缺失总览：只读资源库索引 + 本地模型索引，不联网。"""
        import model_deps
        try:
            limit_items = max(1, min(50000, int(limit_items or 10000)))
        except (TypeError, ValueError):
            limit_items = 10000
        try:
            lib = self._media_lib()
            data = lib.dependency_rows(limit_items)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "读取资源库失败: %s" % str(e)[:200],
                               "refs": []}, ensure_ascii=False)
        rows = data.get("items") if isinstance(data, dict) else []
        index = self._model_index(bool(refresh))
        groups = {}
        for row in rows or []:
            for ref in model_deps.media_refs(row):
                key = ref.casefold()
                group = groups.get(key)
                if group is None:
                    group = groups[key] = {"ref": ref, "count": 0, "items": []}
                group["count"] += 1
                if len(group["items"]) < 20:
                    group["items"].append({
                        "id": row.get("id"),
                        "filename": str(row.get("filename") or "")[:300],
                        "path": str(row.get("path") or ""),
                    })
        out = []
        for group in groups.values():
            match = model_deps.match_ref(index, group["ref"])
            match.update({"count": group["count"], "items": group["items"]})
            out.append(match)
        out.sort(key=lambda m: (0 if not m.get("local") else (1 if m.get("ambiguous") else 2),
                                -int(m.get("count") or 0), str(m.get("ref") or "").casefold()))
        refs_truncated = len(out) > 1000
        out = out[:1000]
        result = {
            "ok": True, "scanned_items": len(rows or []),
            "total_items": int(data.get("total") or 0) if isinstance(data, dict) else len(rows or []),
            "truncated": bool(data.get("truncated")) if isinstance(data, dict) else False,
            "refs_truncated": refs_truncated, "refs": out,
            "library_ready": bool(getattr(self, "model_rows", None)),
            "indexed": len(index.get("entries") or []),
        }
        if not result["library_ready"]:
            result["hint"] = "模型库尚未扫描；当前按目录名建立临时索引，建议先扫描模型库再补齐"
        return json.dumps(result, ensure_ascii=False)

    def analyze_workflow(self, path):
        """解析 ComfyUI 工作流文件（.json / .png 内嵌），返回节点与提示词信息"""
        import re
        path = (path or "").strip()
        if not path or not os.path.exists(path):
            return json.dumps({"ok": False, "msg": "文件不存在"})
        ext = os.path.splitext(path)[1].lower()
        wf = None
        prompt = None
        if ext in (".png", ".webp"):
            # PNG tEXt / WebP 内嵌 chunk 提取 workflow / prompt
            try:
                with open(path, "rb") as handle: data = handle.read()
                if ext == ".png":
                    import struct
                    i = 8
                    while i < len(data):
                        ln = struct.unpack(">I", data[i:i + 4])[0]
                        typ = data[i + 4:i + 8].decode("ascii", "replace")
                        if typ == "tEXt":
                            payload = data[i + 8:i + 8 + ln].decode("latin-1")
                            key, _, val = payload.partition("\x00")
                            if key in ("workflow", "prompt"):
                                if key == "workflow":
                                    wf = val
                                else:
                                    prompt = val
                        elif typ == "IEND":
                            break
                        i += 12 + ln
                else:
                    # WebP：EXIF/ICCP 中可能含，简单尝试整文件文本查找
                    txt = data.decode("utf-8", "ignore")
                    m = re.search(r'"(workflow|prompt)"\s*:\s*(\{.*)', txt)
                    if m:
                        start = txt.find("{", m.start())
                        wf = txt[start:]
            except Exception as e:
                return json.dumps({"ok": False, "msg": "解析失败: %s" % e})
        elif ext in (".json",):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and "nodes" in data:
                    wf = json.dumps(data, ensure_ascii=False)
                elif isinstance(data, dict) and ("prompt" in data or any(isinstance(v, dict) and v.get("class_type") for v in data.values())):
                    # API 格式 prompt：{"节点id": {...}} 或 {"prompt": {...}}
                    prompt = json.dumps(data, ensure_ascii=False)
            except Exception as e:
                return json.dumps({"ok": False, "msg": "JSON 解析失败: %s" % e})
        forge_meta = {}
        novelai_meta = {}
        image_parameters = {}
        if ext in (".png", ".webp", ".jpg", ".jpeg"):
            try:
                from PIL import Image
                with Image.open(path) as im:
                    image_info=dict(im.info)
                    image_parameters={"宽度":im.width,"高度":im.height,"格式":im.format}
                    im.verify()
                wf=image_info.get("workflow") or wf;prompt=image_info.get("prompt") or prompt
                if not wf and not prompt and image_info.get("parameters"):
                    import image_gallery
                    forge_meta=image_gallery.generation(saved=image_info).get("meta") or {}
                elif not wf and not prompt:
                    from comfy_metadata import extract_novelai_metadata
                    novelai_meta=extract_novelai_metadata(image_info)
                    forge_meta=novelai_meta
            except Exception: pass
        if not wf and not prompt and not forge_meta and not image_parameters:
            return json.dumps({"ok": False, "msg": "未找到 ComfyUI 工作流或 Forge / A1111 生成参数"})
        nodes = []
        models = set()
        pos_prompt = ""
        neg_prompt = ""
        if forge_meta:
            pos_prompt=str(forge_meta.get("prompt") or "");neg_prompt=str(forge_meta.get("negativePrompt") or "")
            model=forge_meta.get("Model")
            if not novelai_meta:
                if isinstance(model,str) and model:models.add(model.strip())
                for name in re.findall(r'<(?:lora|lyco):([^:>]+):',pos_prompt,re.I):models.add(name.strip())
        wobj = None
        pobj = None
        prompt_notes = str(novelai_meta.get('promptExtractionNote') or '')
        try:
            if wf:
                wobj = json.loads(wf)
                for n in wobj.get("nodes", []) or []:
                    ntype = n.get("type", "")
                    title = n.get("title", "") or n.get("properties", {}).get("Node name for S&R", "")
                    widgets = n.get("widgets_values") or []
                    inputs = n.get("inputs") or []
                    links = {str(link[0]): link for link in wobj.get("links", []) if isinstance(link, list) and len(link) >= 6}
                    ports = []
                    for port in inputs if isinstance(inputs, list) else []:
                        if not isinstance(port, dict): continue
                        item = {"name": port.get("name", "输入"), "type": port.get("type", ""), "link": port.get("link")}
                        link = links.get(str(port.get("link")))
                        if link: item.update(source=link[1], slot=link[2])
                        ports.append(item)
                    nodes.append({"id": n.get("id"), "type": ntype, "title": title, "position": n.get("pos"), "size": n.get("size"),
                                  "widgets": [str(w) for w in widgets if isinstance(w, (str, int, float))],
                                  "parameter_names_known": False, "inputs": ports,
                                  "outputs": [{"name": o.get("name", "输出"), "type": o.get("type", "")} for o in n.get("outputs", []) if isinstance(o, dict)]})
                    # 引用的模型文件
                    for wv in widgets:
                        if isinstance(wv, str) and wv.lower().endswith((".safetensors", ".ckpt", ".pt", ".pth", ".gguf", ".bin", ".onnx")):
                            models.add(wv)
            if prompt:
                pobj = json.loads(prompt)
                if isinstance(pobj, dict) and isinstance(pobj.get("prompt"), dict): pobj = pobj["prompt"]
                # PNG may carry both UI workflow and API prompt; enrich by actual node ID, not duplicates.
                for k, v in (pobj.items() if isinstance(pobj, dict) else []):
                    cls = (v or {}).get("class_type", "")
                    if cls:
                        ins = v.get("inputs") or {}
                        params = [{"name": name, "value": value} for name, value in ins.items() if not isinstance(value, list)]
                        ports = [{"name": name, "source": value[0], "slot": value[1]} for name, value in ins.items() if isinstance(value, list) and len(value) == 2]
                        known = next((n for n in nodes if str(n.get("id")) == str(k)), None)
                        detail = {"parameters": params, "parameter_names_known": True, "inputs": ports}
                        if known:
                            # Preserve serialized UI socket order/type; API values enrich the same sockets.
                            original = known.get("inputs", [])
                            by_name = {port["name"]:port for port in ports}
                            detail["inputs"] = [{**port, **by_name.pop(port["name"], {})} for port in original]
                            detail["inputs"].extend(by_name.values())
                            known.update(detail)
                        else: nodes.append({"id": k, "type": cls, "title": (v.get("_meta") or {}).get("title", ""), "widgets": [], **detail})
                        for value in ins.values():
                            if isinstance(value, str) and value.lower().endswith((".safetensors", ".ckpt", ".pt", ".pth", ".gguf", ".bin", ".onnx")): models.add(value)
        except Exception:
            pass
        if not forge_meta:
            from comfy_metadata import extract_prompts, extract_model_references
            model_refs = extract_model_references(pobj, wobj)
            models = set(model_refs["models"])
            extracted = extract_prompts(pobj, wobj)
            pos_prompt = extracted.get("prompt", "")
            neg_prompt = extracted.get("negativePrompt", "")
            prompt_notes = extracted.get("promptExtractionNote", "")
        preview_b64 = ""
        if ext in (".png", ".webp", ".jpg", ".jpeg"):
            try:
                from PIL import Image
                import io,base64
                with Image.open(path) as image:
                    image=image.convert("RGB");image.thumbnail((512,512));buf=io.BytesIO();image.save(buf,"JPEG",quality=82)
                    preview_b64=base64.b64encode(buf.getvalue()).decode()
            except Exception: pass
        self._remember_workflow(path)
        return json.dumps({
            "ok": True,
            "file": os.path.basename(path),
            "source_path": path,
            "preview_b64": preview_b64,
            "has_workflow": bool(wf),
            "source": "novelai" if novelai_meta else "forge" if forge_meta else "comfyui" if wf or prompt else "image",
            "generation_parameters": {k:v for k,v in forge_meta.items() if k not in ("prompt","negativePrompt","promptExtractionNote")} if forge_meta else image_parameters if not wf and not prompt else {},
            "edges": [{"source":port["source"], "target":n.get("id"), "input":port.get("name", ""), "slot":port.get("slot",0)} for n in nodes for port in n.get("inputs",[]) if port.get("source") is not None],
            "nodes": nodes,
            "node_count": len(nodes),
            "models": sorted(models),
            "disabled_models": model_refs["disabled_models"] if not forge_meta else [],
            "pos_prompt": pos_prompt,
            "neg_prompt": neg_prompt,
            "prompt_notes": prompt_notes if wf or prompt or forge_meta else "图片未记录工作流或生成参数，仅显示真实图片信息，不推测节点与连线。",
        }, ensure_ascii=False)

    def _images_dir_files(self, p):
        """该权重的本地示例图：新形状是窝里的 `<主干>_image_NN.*`，历史形状是 `<主干>.images/`。

        摊平后帧与权重同级，而存量仍在老目录里（用户决定不搬家），所以两种形状一起认，
        同序号新形状优先。返回绝对路径列表，按序号排、没有序号的手工图排最后。"""
        exts = (".jpg", ".jpeg", ".png", ".webp")
        out = []
        for fp, _kind, _idx in example_media.collect(p, kinds=(example_media.IMAGE,)):
            try:
                if str(fp).lower().endswith(exts) and os.path.isfile(fp):
                    out.append(fp)
            except OSError:
                continue
        return out

    def _images_dir_first(self, p):
        """封面候选回退：有序号的示例图里取序号最小那张，没有序号的按顺序取第一张。"""
        files = self._images_dir_files(p)
        if not files:
            return None
        numbered = [fp for fp in files if _frame_slot(fp) >= 0]
        ordered = sorted(numbered, key=_frame_slot) if numbered else files
        return ordered[0]

    def _cover_stat(self, name, amount=1, elapsed=None, served=False):
        """线程安全的低开销计数；测试用 Api.__new__ 时也能懒初始化。"""
        stats = getattr(self, "_cover_stats", None)
        if not isinstance(stats, dict):
            stats = {"memory_hits": 0, "disk_hits": 0, "misses": 0,
                     "corrupt": 0, "served": 0, "bytes": 0, "ms": 0.0,
                     "last_ms": 0.0, "requests": 0}
            self._cover_stats = stats
        lock = getattr(self, "_cover_stats_lock", None)
        if lock is None:
            lock = threading.RLock()
            self._cover_stats_lock = lock
        with lock:
            stats[name] = stats.get(name, 0) + amount
            if served:
                stats["served"] = stats.get("served", 0) + 1
            if elapsed is not None:
                stats["ms"] = round(float(stats.get("ms", 0.0)) + elapsed, 3)
                stats["last_ms"] = round(float(elapsed), 3)

    def _cover_thumb_raw(self, p, cover, size, seq=0, thumb_dir=None):
        """单张封面缩略图的 JPEG bytes；融合内存 LRU、磁盘命中、JPEG 校验与源图回退。

        返回 bytes 而不是 base64：本机封面端点直接写字节，旧 get_covers 再编码。
        磁盘文件头尾不合法时删除并重新生成，避免截断缓存被永久复用。
        """
        started = time.perf_counter()
        result = b""
        self._cover_stat("requests")
        try:
            stt = os.stat(cover)
            edge = int(size)
            source = os.path.normcase(os.path.abspath(cover))
            key = (p, source, int(stt.st_mtime_ns), int(stt.st_size), edge) + ((int(seq),) if seq else ())
            lock = getattr(self, "_cover_cache_lock", None)
            if lock is None:
                lock = threading.RLock()
                self._cover_cache_lock = lock
            cache = getattr(self, "_cover_cache", None)
            if not isinstance(cache, dict):
                cache = {}
                self._cover_cache = cache
            with lock:
                hit = cache.pop(key, None)
                if hit:
                    cache[key] = hit
            if hit:
                raw = hit if isinstance(hit, bytes) else b""
                if isinstance(hit, str):
                    try:
                        import base64
                        raw = base64.b64decode(hit)
                    except Exception:
                        raw = b""
                if cover_cache.valid_jpeg(raw):
                    self._cover_stat("memory_hits")
                    result = raw
                    return result

            import hashlib
            disk_paths = []
            persistent_path = None
            if not seq:
                disk_dir = os.path.join(config.APP_DIR, "detail_thumb_cache")
                sig = "%s|%d|%d|%d" % (source, int(stt.st_mtime_ns), int(stt.st_size), edge)
                persistent_path = os.path.join(
                    disk_dir, "cov-%d-%s.jpg" % (edge, hashlib.sha1(sig.encode("utf-8")).hexdigest()[:32]))
                disk_paths.append(persistent_path)
            if thumb_dir:
                try:
                    mtime = int(stt.st_mtime)
                except Exception:
                    mtime = 0
                cache_key = hashlib.sha1(source.encode("utf-8")).hexdigest()
                cache_sub = "_%d" % int(seq) if seq else ""
                disk_paths.append(os.path.join(
                    thumb_dir, "%s_%d_%d%s.jpg" % (cache_key, mtime, edge, cache_sub)))

            def remember(raw):
                with lock:
                    cache[key] = raw
                    cache_bytes = sum(len(v) for v in cache.values() if isinstance(v, (bytes, str)))
                    while len(cache) > 192 or cache_bytes > 96 * 1024 * 1024:
                        oldest = next(iter(cache))
                        old = cache.pop(oldest)
                        cache_bytes -= len(old) if isinstance(old, (bytes, str)) else 0

            for cache_path in disk_paths:
                try:
                    if os.path.isfile(cache_path) and not os.path.islink(cache_path):
                        with open(cache_path, "rb") as fh:
                            raw = fh.read(_THUMB_FETCH_CAP + 1)
                        if raw and len(raw) <= _THUMB_FETCH_CAP and cover_cache.valid_jpeg(raw):
                            remember(raw)
                            self._cover_stat("disk_hits")
                            result = raw
                            return result
                        if raw:
                            try:
                                os.unlink(cache_path)
                            except OSError:
                                pass
                            self._cover_stat("corrupt")
                except Exception:
                    pass

            from PIL import Image
            import io
            with Image.open(cover) as original:
                original.draft("RGB", (edge, edge))
                original.thumbnail((edge, edge), Image.Resampling.LANCZOS)
                im = original.convert("RGB")
            try:
                buf = io.BytesIO()
                im.save(buf, "JPEG",
                        quality=(96 if edge >= 1024 else 88 if edge > 320 else 82),
                        subsampling=(0 if edge >= 1024 else 2))
                raw = buf.getvalue()
            finally:
                im.close()

            import tempfile
            for cache_path in disk_paths:
                try:
                    if cache_path == persistent_path:
                        with lock:
                            if getattr(self, "_cover_disk_root", None) != os.path.dirname(cache_path):
                                os.makedirs(os.path.dirname(cache_path), exist_ok=True)
                                self._cover_disk_count = len([
                                    n for n in os.listdir(os.path.dirname(cache_path)) if n.startswith("cov-")])
                                self._cover_disk_root = os.path.dirname(cache_path)
                            if getattr(self, "_cover_disk_count", 0) >= 20000:
                                continue
                            existed = os.path.exists(cache_path)
                        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
                        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(cache_path), suffix=".tmp")
                        try:
                            with os.fdopen(fd, "wb") as fh:
                                fh.write(raw)
                            os.replace(tmp, cache_path)
                        finally:
                            if os.path.exists(tmp):
                                os.unlink(tmp)
                        if not existed:
                            with lock:
                                self._cover_disk_count = getattr(self, "_cover_disk_count", 0) + 1
                    else:
                        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
                        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(cache_path), suffix=".tmp")
                        try:
                            with os.fdopen(fd, "wb") as fh:
                                fh.write(raw)
                            os.replace(tmp, cache_path)
                        finally:
                            if os.path.exists(tmp):
                                os.unlink(tmp)
                except Exception:
                    pass
            remember(raw)
            self._cover_stat("misses")
            result = raw
            return result
        except Exception:
            return b""
        finally:
            if result:
                self._cover_stat("bytes", len(result))
            self._cover_stat("ms", elapsed=time.perf_counter() - started,
                             served=bool(result))

    def _cover_thumb(self, p, cover, size, seq=0, thumb_dir=None):
        """旧 RPC 契约：返回 base64；内部复用 _cover_thumb_raw 的内存/磁盘缓存。"""
        raw = self._cover_thumb_raw(p, cover, size, seq, thumb_dir)
        if not raw:
            return ""
        import base64
        return base64.b64encode(raw).decode()

    def _cover_disk_dirs(self):
        dirs = []
        try:
            root = posix_compat.thumb_cache_dir()
            if root:
                dirs.append(root)
        except Exception:
            pass
        dirs.append(os.path.join(config.APP_DIR, "detail_thumb_cache"))
        return list(dict.fromkeys(os.path.abspath(d) for d in dirs if d))

    @staticmethod
    def _cover_cache_file(name):
        """只把本模块写出的缩略图计入 GC，绝不碰 thumb_cache 里的其他用户文件。"""
        import re
        return bool(re.match(r"^[0-9a-f]{40}_\d+_\d+(?:_\d+)?\.jpg$", name)
                    or re.match(r"^cov-\d+-[0-9a-f]{32}\.jpg$", name)
                    or re.match(r"^[0-9a-f]{64}\.jpg$", name))

    def _cover_disk_stats(self, refresh=False):
        now = time.time()
        cached = getattr(self, "_cover_disk_stats_cache", None)
        if cached and not refresh and now - float(getattr(self, "_cover_disk_stats_at", 0) or 0) < 5:
            return cached
        out = {"dirs": [], "files": 0, "bytes": 0}
        for root in self._cover_disk_dirs():
            if not os.path.isdir(root):
                continue
            count = size = 0
            try:
                with os.scandir(root) as entries:
                    for entry in entries:
                        try:
                            if entry.is_file(follow_symlinks=False) and self._cover_cache_file(entry.name):
                                count += 1
                                size += entry.stat(follow_symlinks=False).st_size
                        except OSError:
                            continue
            except OSError:
                continue
            out["dirs"].append({"path": root, "files": count, "bytes": size})
            out["files"] += count
            out["bytes"] += size
        self._cover_disk_stats_cache = out
        self._cover_disk_stats_at = now
        return out

    def cover_cache_stats(self):
        """封面缓存观测：内存命中、磁盘命中、源图解码、字节与磁盘占用。"""
        mem = getattr(self, "_cover_cache", {}) or {}
        mem_bytes = sum(len(v) for v in mem.values() if isinstance(v, (bytes, str)))
        stats = dict(getattr(self, "_cover_stats", {}) or {})
        disk = self._cover_disk_stats(refresh=True)
        return {"ok": True, "memory": {"entries": len(mem), "bytes": mem_bytes},
                "stats": stats, "disk": disk, "roles": dict(cover_cache.ROLE_SIZES),
                "base_url": browser_bridge.base_url()}

    def cover_cache_gc(self, max_bytes=256 * 1024 * 1024, dry_run=False):
        """按字节上限清理派生缩略图；只删本模块命名的文件，可 dry-run。"""
        try:
            max_bytes = max(16 * 1024 * 1024, int(max_bytes or 256 * 1024 * 1024))
        except (TypeError, ValueError):
            max_bytes = 256 * 1024 * 1024
        files = []
        for root in self._cover_disk_dirs():
            if not os.path.isdir(root):
                continue
            try:
                with os.scandir(root) as entries:
                    for entry in entries:
                        try:
                            if entry.is_file(follow_symlinks=False) and self._cover_cache_file(entry.name):
                                stt = entry.stat(follow_symlinks=False)
                                files.append((stt.st_mtime, stt.st_size, entry.path))
                        except OSError:
                            continue
            except OSError:
                continue
        total = sum(size for _, size, _ in files)
        before = total
        removed = removed_bytes = 0
        for _, size, path in sorted(files, key=lambda item: item[0]):
            if total <= max_bytes:
                break
            if dry_run:
                removed += 1
                removed_bytes += size
                total -= size
                continue
            try:
                os.unlink(path)
                removed += 1
                removed_bytes += size
                total -= size
            except OSError:
                continue
        if removed and not dry_run:
            self._cover_disk_stats_cache = None
        return {"ok": True, "dry_run": bool(dry_run), "before_bytes": before,
                "removed": removed, "removed_bytes": removed_bytes, "after_bytes": total,
                "limit_bytes": max_bytes}

    def _cover_cache_startup(self):
        """启动后低成本维护：超过上限才清理；不阻塞窗口与扫描。"""
        try:
            if self._cover_disk_stats(refresh=True)["bytes"] > 256 * 1024 * 1024:
                self.cover_cache_gc(256 * 1024 * 1024)
        except Exception:
            pass

    def _cover_registry(self):
        lock = getattr(self, "_cover_tokens_lock", None)
        if lock is None:
            lock = threading.RLock()
            self._cover_tokens_lock = lock
        with lock:
            if not isinstance(getattr(self, "_cover_tokens", None), dict):
                self._cover_tokens = cover_cache.load_registry(cover_cache.registry_path(config.APP_DIR))
            return self._cover_tokens

    def cover_urls(self, paths, role="thumb"):
        """返回模型封面在本机桥上的稳定 URL；页面由 WebView2 自己做 HTTP 磁盘缓存。"""
        base = browser_bridge.base_url()
        if not base:
            return json.dumps({"ok": False, "urls": {}, "reason": "bridge_unavailable"}, ensure_ascii=False)
        if isinstance(paths, str):
            try:
                paths = json.loads(paths)
            except Exception:
                paths = [paths]
        if not isinstance(paths, (list, tuple)):
            paths = []
        edge = cover_cache.role_size(role)
        registry = self._cover_registry()
        out = {}
        dirty = False
        for p in list(paths)[:200]:
            if not p or _cover_missing_get(p):
                continue
            cover = _cover_for(p)
            if not cover or not os.path.isfile(cover):
                cover = self._images_dir_first(p)
                if cover:
                    _cover_index_remember(p, cover)
            if not cover or not os.path.isfile(cover):
                _cover_missing_remember(p)
                continue
            try:
                stt = os.stat(cover)
            except OSError:
                continue
            token, changed = cover_cache.register(registry, p, cover)
            dirty = dirty or changed
            out[p] = "%s/api/cover?k=%s&edge=%d&v=%d" % (base, token, edge, int(stt.st_mtime_ns))
        if dirty:
            cover_cache.save_registry(cover_cache.registry_path(config.APP_DIR), registry)
        _cover_index_save()
        _cover_missing_save()
        return json.dumps({"ok": True, "urls": out, "role": str(role or "thumb"),
                           "edge": edge}, ensure_ascii=False)

    def _cover_file_url(self, path, size=256, registry=None):
        """独立图片文件（轮播帧/poster）的本机 URL；bridge 不可用返回空串。"""
        base = browser_bridge.base_url()
        if not base or not path or not os.path.isfile(path) or _is_reparse_path(path):
            return ""
        try:
            stt = os.stat(path)
        except OSError:
            return ""
        reg = registry if isinstance(registry, dict) else self._cover_registry()
        token, changed = cover_cache.register_file(reg, path)
        if changed:
            self._cover_tokens_dirty = True
        edge = cover_cache.normalize_edge(size)
        return "%s/api/cover?k=%s&edge=%d&v=%d" % (base, token, edge, int(stt.st_mtime_ns))

    def cover_http(self, k="", edge="256"):
        """浏览器桥 /api/cover 的字节响应；只认 cover_urls 登记过的 token。"""
        token = str(k or "").strip()
        entry = self._cover_registry().get(token)
        if not entry:
            return {"ok": False, "code": 404, "msg": "封面令牌无效"}
        cover = str(entry.get("cover") or "")
        if not cover or not os.path.isfile(cover) or _is_reparse_path(cover):
            return {"ok": False, "code": 404, "msg": "封面不存在"}
        try:
            wanted = cover_cache.normalize_edge(int(edge))
        except (TypeError, ValueError, OverflowError):
            wanted = cover_cache.role_size()
        raw = self._cover_thumb_raw(entry.get("model") or "", cover, wanted, 0,
                                    posix_compat.thumb_cache_dir())
        if not raw:
            return {"ok": False, "code": 404, "msg": "封面生成失败"}
        try:
            stt = os.stat(cover)
            etag = '"%s-%d-%d-%d"' % (token[:16], wanted, int(stt.st_mtime_ns), int(stt.st_size))
            import email.utils
            last_modified = email.utils.formatdate(stt.st_mtime, usegmt=True)
        except OSError:
            etag = '"%s-%d"' % (token[:16], wanted)
            last_modified = ""
        return {"ok": True, "body": raw, "mime": "image/jpeg", "etag": etag,
                "cache_control": "private, max-age=31536000, immutable",
                "last_modified": last_modified}

    def get_covers(self, paths, size=64, cache_dir=None):
        """批量返回封面（JSON：{path: base64}），融合索引、示例帧回退与两套磁盘缓存。

        cache_dir 为空时取 posix_compat.thumb_cache_dir()；显式传入时保留本地缓存目录契约。
        size 夹取 64..1280，避免失控请求把原图解码进内存。
        """
        out = {}
        try:
            size = max(64, min(1280, int(size)))
        except (TypeError, ValueError, OverflowError):
            size = 64
        if cache_dir:
            thumb_dir = cache_dir
        else:
            try:
                thumb_dir = posix_compat.thumb_cache_dir()
            except Exception:
                thumb_dir = None
        for p in (paths or [])[:80]:
            if _cover_missing_get(p):
                continue
            cover = _cover_for(p)
            if not cover or not os.path.exists(cover):
                cover = self._images_dir_first(p)
                if cover:
                    _cover_index_remember(p, cover)
            if not cover or not os.path.exists(cover):
                _cover_missing_remember(p)
                continue
            thumb = self._cover_thumb(p, cover, size, 0, thumb_dir)
            if thumb:
                out[p] = thumb
        _cover_index_save()
        _cover_missing_save()
        return json.dumps(out, ensure_ascii=False)

    def _remote_frame_thumb(self, url, size=_WATERFALL_THUMB_W):
        """远程帧的显示 src：磁盘上已有这一档就直接出本地 b64（第二次打开零网络），
        否则出 CDN 缩略档 URL 交给浏览器并行加载，同时排一次后台入盘。

        档位由调用方给定且默认就是瀑布流那一档（_WATERFALL_THUMB_W，也是 _civitai_thumb_url 的默认档）：
        浏览器拿的那一档与我们落盘/查键的那一档必须是同一个数，否则第二次永远不命中。
        详情缩略条传 _DETAIL_THUMB_W —— 它随后会替每张帧调一次 get_cover_b64（默认 512），
        两边同档才能命中同一份磁盘缓存；异档等于同一帧取两次，第二次打开也白跑一趟网络。"""
        u = str(url or "").strip()
        if not u:
            return ""
        size = _thumb_size(size)
        cached = self._url_thumb_b64(u, size)
        if cached:
            return cached if cached.startswith("data:") else "data:image/jpeg;base64," + cached
        self._warm_url_thumb(u, size)
        return _civitai_thumb_url(u, size)

    def get_covers_multi(self, paths, size=220, n=3, urls=False):
        """批量返回轮播帧（JSON：{path: [[src, isVideo], [mp4, True, poster, infoIndex], ...]}）。

        帧顺序 = **本地优先于远程**：封面（.preview.* 或 .images 里第一张**静帧**）→ 按 info 序号依次取帧，
        该序号本地已落盘就用本地 b64（同帧绝不重复出远程 URL），本地没有才用 .civitai.info 的
        远程 URL → 无序号的本地图片补位。视频项的 image_XX.jpg 归它自己当 poster，不另立一张静帧
        （否则同一份字节出两次，卡片载荷翻倍，还把视频伪装成照片）。
        远程静帧与视频 poster 都走 _remote_frame_thumb：
        磁盘上已有这一档就直接出 data:（第二次打开完全不碰网络），没有才出 CDN 缩略档并排一次后台入盘。
        视频项一律走 _is_video_entry 判定，只返回可播源（本地 video_XX.mp4 的 file URI，否则 mp4 直链）
        并标 isVideo=True；第三格是它的首帧静图（本地 image_XX.jpg 的 data:，否则 info 的 imageUrl
        缩略档，都没有才空），第四格是该帧在 info.images[] 里的序号——抓帧回传要按这个序号落盘，
        远程 mp4 的 URL 里推不出序号，让前端猜就会把别帧的首帧写成这个文件名。以前视频帧第三格根本没有：
        前端 <video preload="metadata"> 起播前就是一块空白，只有 hover 播起来才看见画面，
        本地 mp4 已落盘的分支更是连 poster 都不给。

        以前这里是「info 不足 n 张才用本地补位」，且只按 type 判视频 —— 真实库的 images[] 100% 没有
        type 字段，于是 22.3% 的 .mp4 被当成静帧塞给 <img>：拿到的是 content-type: video/mp4 的
        1.2~2.3MB 视频字节，图片永远解码不出来、带宽却已经花掉。没有 poster 的老 info 现在也不再
        伪造一个指向 mp4 的「图片 URL」。"""
        out = {}
        try:
            size = int(size or 220)
        except Exception:
            size = 220
        try:
            n = max(1, min(int(n or 3), 12))
        except Exception:
            n = 3
        try:
            thumb_dir = posix_compat.thumb_cache_dir()
        except Exception:
            thumb_dir = None
        frame_registry = self._cover_registry() if urls is True else None
        for p in (paths or [])[:80]:
            try:
                items = []
                emitted = set()   # 已出帧的本地文件（normcase 绝对路径），防同帧重复

                def _data(b):
                    return b if b.startswith("data:") else "data:image/jpeg;base64," + b

                # 先读 info 再挑封面：视频项的 image_XX.jpg 只是那条视频自己的首帧，不许再当一张独立
                # 静帧出一次。以前封面按字典序抓到它就以「静帧」身份出一份，循环里又作为 poster 出第二份
                # ——同一份字节挂两次，瀑布流载荷翻倍，还把一段视频伪装成一帧照片。
                info = {}
                try:
                    fp_info = model_manager.find_info_file(p)
                    if fp_info and os.path.exists(fp_info):
                        with open(fp_info, "r", encoding="utf-8") as fh:
                            info = json.load(fh)
                except Exception:
                    info = {}
                if not isinstance(info, dict):
                    info = {}
                base_p = os.path.splitext(p)[0]
                remote = {i: im for i, im in enumerate(info.get("images") or []) if isinstance(im, dict)}
                local_by_idx = {}
                unnumbered = []
                for fp in self._images_dir_files(p):
                    k = _frame_slot(fp)
                    if k >= 0:
                        local_by_idx.setdefault(k, fp)
                    else:
                        unnumbered.append(fp)
                video_idx = {i for i, im in remote.items() if _is_video_entry(im)}
                cover = _cover_for(p)
                if cover and _frame_slot(cover) in video_idx:
                    cover = None   # 视频首帧只归视频项，不能另立静帧封面
                if not cover or not os.path.exists(cover):
                    stills = [local_by_idx[k] for k in sorted(local_by_idx) if k not in video_idx]
                    cover = (stills or unnumbered or [""])[0]
                if cover and os.path.exists(cover):
                    src = self._cover_file_url(cover, size, frame_registry) if urls is True else ""
                    if src:
                        items.append([src, False])
                        emitted.add(os.path.normcase(os.path.abspath(cover)))
                    else:
                        b = self._cover_thumb(p, cover, size, 0, thumb_dir)
                        if b:
                            items.append([_data(b), False])
                            emitted.add(os.path.normcase(os.path.abspath(cover)))
                # 封面占了哪个序号，那个序号的远程 URL 就不能再出一次。
                # 只按 normcase 路径去重不够：封面常是 image_02.jpg（字典序首图或具名封面），
                # 此时 local_by_idx[1] 命中「已出过」被跳过，循环却继续走远程分支，同一帧出两层。
                # 认不出序号的封面（具名 .preview.png 之类）仍按老约定视作占第 1 帧。
                cover_slot = max(0, _frame_slot(cover)) if cover else 0
                seq = 1
                for i in sorted(set(local_by_idx) | set(remote)):
                    if len(items) >= n:
                        break
                    if items and i not in video_idx and i == cover_slot:
                        continue   # 该帧已由封面占位，不再重复出远程 URL
                    img = remote.get(i)
                    local_fp = local_by_idx.get(i)
                    if i not in video_idx and local_fp and os.path.normcase(os.path.abspath(local_fp)) not in emitted:
                        src = self._cover_file_url(local_fp, size, frame_registry) if urls is True else ""
                        if not src:
                            b = self._cover_thumb(p, local_fp, size, seq, None)
                            src = _data(b) if b else ""
                        if src:
                            items.append([src, False])
                            seq += 1
                            emitted.add(os.path.normcase(os.path.abspath(local_fp)))
                        continue
                    if img is None:
                        continue
                    if _is_video_entry(img):
                        # 帧三元组 [src, isVideo, poster]：视频帧自带首帧静图，起播前不再是一片空白。
                        # poster 优先本地 <名>.images/image_XX.jpg（补帧与前端抓帧都写这个名），
                        # 没有才回落到 info 的 imageUrl（老 info 连这个字段都没有 → 空，由前端抓帧补上）。
                        poster = ""
                        poster_fp = local_by_idx.get(i)
                        if poster_fp:
                            poster = self._cover_file_url(poster_fp, size, frame_registry) if urls is True else ""
                            if not poster:
                                b = self._cover_thumb(p, poster_fp, size, seq, None)
                                if b:
                                    poster = _data(b)
                        if not poster:
                            poster = self._remote_frame_thumb(_still_poster_url(img) or None)
                        local_uri = _file_uri(_find_local_video(base_p, i + 1))
                        if local_uri:
                            items.append([local_uri, True, poster, i])   # 本地落盘视频：离线可播
                            continue
                        mp4 = _video_source_url(img)
                        if mp4:
                            items.append([mp4, True, poster, i])         # 远程 mp4：hover 时流式播放
                    else:
                        u = str(img.get("url") or "").strip()
                        if u:
                            items.append([self._remote_frame_thumb(u), False])
                # 无序号对应的本地图片最后补位（自定义文件名，例如 image_cover.png）
                if len(items) < n:
                    for fimg in unnumbered:
                        if os.path.normcase(os.path.abspath(fimg)) in emitted:
                            continue
                        src = self._cover_file_url(fimg, size, frame_registry) if urls is True else ""
                        if not src:
                            b = self._cover_thumb(p, fimg, size, seq, None)
                            src = _data(b) if b else ""
                        if src:
                            items.append([src, False])
                            seq += 1
                            emitted.add(os.path.normcase(os.path.abspath(fimg)))
                            if len(items) >= n:
                                break
                if items:
                    out[p] = items
            except Exception:
                continue
        _cover_index_save()
        if urls is True and getattr(self, "_cover_tokens_dirty", False):
            cover_cache.save_registry(cover_cache.registry_path(config.APP_DIR), frame_registry or {})
            self._cover_tokens_dirty = False
        return json.dumps(out, ensure_ascii=False)

    def get_settings_dirty(self):
        return bool(getattr(self,"_settings_dirty",False))

    def set_settings_dirty(self, dirty):
        self._settings_dirty=bool(dirty)
        return True

    def open_url(self, url):
        from urllib.parse import urlsplit, urlunsplit
        original=urlsplit(str(url or ''))
        if original.hostname in ('civitai.com','civitai.red','www.civitai.com','www.civitai.red'):
            site=str(self.cfg.get('site_domain') or 'civitai.red').strip()
            preferred=urlsplit(site if '://' in site else 'https://'+site)
            if preferred.scheme in ('http','https') and preferred.hostname and not preferred.username and not preferred.password:
                url=urlunsplit((preferred.scheme,preferred.netloc,original.path,original.query,original.fragment))
        if not posix_compat.IS_WINDOWS:
            return posix_compat.open_url(url)
        try:
            os.startfile(url)
            return True
        except Exception:
            return False

    def pick_dir(self):
        """弹出文件夹选择对话框（新手引导/设置用），返回路径或空"""
        try:
            import webview as _wv
            w = _wv.windows[0] if _wv.windows else None
            if w is None:
                return ""
            result = w.create_file_dialog(_wv.FOLDER_DIALOG)
            if isinstance(result, (list, tuple)) and result:
                return str(result[0])
            return str(result) if result else ""
        except Exception:
            return ""

    def pick_state_backup(self):
        """选择 CFT 状态备份 ZIP；取消返回空串。"""
        try:
            import webview as _wv
            w = _wv.windows[0] if _wv.windows else None
            if w is None:
                return ""
            result = w.create_file_dialog(
                _wv.OPEN_DIALOG, file_types=("CFT 状态备份 (*.zip)",))
            if isinstance(result, (list, tuple)) and result:
                return str(result[0])
            return str(result) if result else ""
        except Exception:
            return ""

    def pick_file(self):
        """弹出文件选择对话框（工作流分析用），返回路径或空"""
        try:
            import webview as _wv
            w = _wv.windows[0] if _wv.windows else None
            if w is None:
                return ""
            result = w.create_file_dialog(
                _wv.OPEN_DIALOG,
                file_types=("工作流 / 图片 (*.json;*.png;*.webp;*.jpg;*.jpeg)",),
            )
            if isinstance(result, (list, tuple)) and result:
                return str(result[0])
            return str(result) if result else ""
        except Exception:
            return ""

    def _collect_tree(self, root, rel_prefix=""):
        """递归收集目录树（含多级子文件夹）"""
        tree = []
        try:
            entries = sorted(os.listdir(root))
        except Exception:
            return tree
        for d in entries:
            p = os.path.join(root, d)
            if os.path.isdir(p) and not d.startswith(".") and not d.lower().endswith(".images"):
                rel = rel_prefix + d
                tree.append({
                    "name": d,
                    "path": rel,
                    "children": self._collect_tree(p, rel + "/"),
                })
        return tree

    def folder_picker_status(self, paths):
        """只检查目录状态，不创建目录、不删除文件。"""
        if not isinstance(paths, list): return []
        return [{"path": p, "exists": os.path.isdir(p), "valid": os.path.isdir(p) and self._target_allowed(p)}
                for p in paths[:10000] if isinstance(p,str) and p.strip()]

    def forget_folder_record(self, path):
        """删除收藏/失效记录；绝不删除磁盘目录或修改下载任务/历史。"""
        if not isinstance(path,str) or not path.strip(): return {"ok":False,"msg":"目录记录无效"}
        norm=lambda p:os.path.normcase(os.path.abspath(p))
        parent=norm(path);missing=not os.path.isdir(path)
        within=lambda p:isinstance(p,str) and (norm(p)==parent or (missing and norm(p).startswith(parent+os.sep)))
        changes={"folder_picker_favorites":[p for p in self.cfg.get("folder_picker_favorites",[]) if not within(p)]}
        if missing:
            changes['folder_picker_folded']=[p for p in self.cfg.get('folder_picker_folded',[]) if not within(p)]
            target=self.cfg.get('download_target_dir') or ''
            if target and within(target): changes['download_target_dir']=''
        if not self.save_config(changes):return {"ok":False,"msg":"记录保存失败，未移除，请重试"}
        return {"ok":True,"missing":missing,"preferences":changes,"msg":"已删除失效目录记录（未删除磁盘文件）" if missing else "已取消该目录收藏（未删除磁盘文件）"}

    def open_folder_location(self, path):
        """打开目录所在的父目录；失效路径回退到最近仍存在的祖先目录。"""
        if not isinstance(path,str) or not path.strip():return {"ok":False,"msg":"目录路径无效"}
        folder=os.path.dirname(os.path.abspath(path))
        while folder and not os.path.isdir(folder):
            parent=os.path.dirname(folder)
            if parent==folder:return {"ok":False,"msg":"找不到可打开的上级目录"}
            folder=parent
        if not folder:return {"ok":False,"msg":"找不到可打开的上级目录"}
        return self.open_in_folder(folder)

    def get_model_appearance_targets(self):
        """Read-only choices from the complete scanned inventory, including hidden models."""
        inventory = getattr(self, '_model_inventory', None)
        if inventory is None:
            inventory = getattr(self, 'model_rows', [])
        bases, folders = {}, {}
        roots = sorted((config.normalize_model_style_folder(p) for p in self._models_roots()), key=len, reverse=True)
        def sample(row):
            return {key: row.get(key, '') for key in ('path', 'base', 'type', 'type_filter')}
        for row in inventory:
            path = str(row.get('path') or '').replace('\\', '/')
            label = str(row.get('base') or '未记录底模').strip() or '未记录底模'
            key = 'base:' + label.lower()
            if key not in bases: bases[key] = {'key': key, 'label': label, 'count': 0, 'sample': sample(row)}
            bases[key]['count'] += 1
            directory = path.rpartition('/')[0]
            normalized = config.normalize_model_style_folder(directory)
            root = next((p for p in roots if normalized == p or normalized.startswith(p + '/')), '')
            while normalized:
                key = 'folder:' + normalized
                if key not in folders: folders[key] = {'key': key, 'label': directory, 'count': 0, 'sample': sample(row)}
                folders[key]['count'] += 1
                if not root or normalized == root: break
                directory = directory.rpartition('/')[0]
                normalized = config.normalize_model_style_folder(directory)
        return {'bases': sorted(bases.values(), key=lambda x: x['label'].lower()),
                'folders': sorted(folders.values(), key=lambda x: x['label'].lower()),
                'model_count': len(inventory)}

    def get_folders(self):
        root = self.cfg.get("models_dir") or self.cfg.get("download_dir") or ""
        if not root or not os.path.isdir(root):
            roots=self._models_roots()
            fallback=self.cfg.get('download_dir') or ''
            root=roots[0] if roots else (fallback if os.path.isdir(fallback) else root)
        cached = getattr(self, '_folder_tree_cache', None)
        if cached and cached[0] == root and time.monotonic() - cached[1] < 30:
            tree = cached[2]
        else:
            tree = self._collect_tree(root) if root and os.path.isdir(root) else []
            self._folder_tree_cache = (root, time.monotonic(), tree)
        hidden = list(self.cfg.get("hidden_model_folders") or [])
        return json.dumps({
            "root": root,
            "exists": bool(root and os.path.isdir(root)),
            "tree": tree,
            "hidden": hidden,
            "visibility": model_filters.folder_choices(self.cfg),
            "include_subfolders": self.cfg.get("model_folder_include_subfolders", True) is not False,
            "show_root": bool(self.cfg.get("show_root_models", True)),
        }, ensure_ascii=False)

    def hf_list_files(self, url):
        """解析 HuggingFace 链接，返回文件列表 JSON 字符串：
        {ok, repo, rev, files:[{path, size}]}；单文件链接直接返回该文件"""
        import re
        import urllib.request
        m = re.match(r"https?://huggingface\.co/([^/]+/[^/]+)(.*)$", (url or "").strip())
        if not m:
            return json.dumps({"ok": False, "msg": "不是 HuggingFace 链接"})
        repo = m.group(1)
        rest = m.group(2) or ""
        # 单文件：resolve / blob
        fm = re.match(r"/(resolve|blob)/([^/]+)/(.+)$", rest)
        if fm:
            rev, path = fm.group(2), fm.group(3)
            return json.dumps({"ok": True, "repo": repo, "rev": rev,
                               "files": [{"path": path, "size": 0, "type": "file"}]})
        # 仓库 / tree → 递归列文件（expand=true 带 size）
        tm = re.match(r"/tree/([^/]+)", rest)
        rev = tm.group(1) if tm else "main"
        api_url = "https://huggingface.co/api/models/%s/tree/%s?recursive=true&expand=true" % (repo, rev)
        try:
            req = urllib.request.Request(api_url, headers={"User-Agent": "CivitaiFreeTool/1.3"})
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
        except Exception as e:
            return json.dumps({"ok": False, "msg": "列文件失败: %s" % e})
        files = []
        for it in data or []:
            if it.get("type") != "file":
                continue
            p = it.get("path", "")
            if p.endswith("/") or p.endswith(".gitattributes"):
                continue
            files.append({"path": p, "size": it.get("size") or 0, "type": "file"})
        files.sort(key=lambda x: -x["size"])
        return json.dumps({"ok": True, "repo": repo, "rev": rev, "files": files})

    def hf_enqueue(self, repo, rev, paths):
        """把 HuggingFace 文件加入下载队列（保留相对子目录结构）"""
        import downloader
        batch = {"batch_id": uuid.uuid4().hex, "batch_started_at": time.time()}
        n = 0
        for p in (paths or []):
            rel = p.replace("\\", "/")
            dl_url = "https://huggingface.co/%s/resolve/%s/%s" % (repo, rev, rel)
            sub = os.path.dirname(rel)
            task = downloader.DownloadTask(
                url=dl_url,
                dest_dir="",   # 落地目录到下载开始时按「当前目标 + hf_rel」解析
                filename=os.path.basename(rel),
                info={**batch, "source": "hf", "repo": repo, "rel_path": rel, "hf_rel": sub},
            )
            try:
                self.dl.add_task(task)
                n += 1
            except Exception:
                pass
        return {"ok": True, "added": n}

    def save_folders(self, hidden, show_root, visibility=None):
        """保存文件夹显示设置；写盘失败不改变当前筛选。"""
        if not isinstance(hidden, list) or any(not isinstance(p,str) for p in hidden): return False
        if visibility is not None and (not isinstance(visibility,dict) or any(not model_filters.folder_key(p) or not isinstance(v,bool) for p,v in visibility.items())): return False
        previous = dict(self.cfg)
        self.cfg["model_folder_visibility"] = ({model_filters.folder_key(p):v for p,v in visibility.items()} if visibility is not None else {model_filters.folder_key(p):False for p in hidden if model_filters.folder_key(p)})
        self.cfg["hidden_model_folders"] = list(hidden or [])
        self.cfg["show_root_models"] = bool(show_root)
        try:
            if config.save(self.cfg) is False:
                raise OSError("folder settings were not saved")
        except Exception:
            self.cfg.clear()
            self.cfg.update(previous)
            return False
        # Visibility is an in-memory projection of the complete inventory, never a new disk scan.
        self._apply_model_visibility()
        return True

    def mm_verify(self, paths=None):
        """校验哈希 + 补全元数据（后台线程）"""
        paths = paths or []
        rows = [r for r in self.model_rows if r["path"] in paths] if paths else list(self.model_rows)
        if not rows:
            return {"started": False, "msg": "请先扫描模型"}
        self.mm_progress = {"running": True, "total": len(rows), "done": 0, "msg": "", "result": None}

        def work():
            api = self._new_api()
            for r in rows:
                try:
                    sha = model_manager.compute_sha256(r["path"])
                    if sha:
                        v = api.get_model_version_by_hash(sha)
                        r["sha256"] = sha
                        r["hash"] = "一致"
                        if not r.get("modelId") and v.get("modelId"):
                            r["modelId"] = v["modelId"]
                            r["url"] = self._site_url(v["modelId"])
                        if not r.get("verId") and v.get("id"):
                            r["verId"] = v["id"]
                        if not r.get("type") and v.get("type"):
                            r["type"] = v["type"]
                        if not r.get("base") and v.get("baseModel"):
                            r["base"] = v["baseModel"]
                        if not r.get("trainedWords") and v.get("trainedWords"):
                            r["trainedWords"] = v["trainedWords"]
                        # 补全完整元数据（详情页实际读取的 info 文件 + .json）
                        try:
                            if r.get("modelId"):
                                m = api.get_model(r["modelId"])
                                sd_d = (self.cfg.get("site_domain", "civitai.red") or "civitai.red").strip("/")
                                site_base = sd_d if "://" in sd_d else "https://" + sd_d
                                fi = reverse_parse.build_info(m, v, site_base)
                                fs = reverse_parse.build_sd_metadata(m, v, site_base)
                                b, _ = os.path.splitext(r["path"])
                                info_target = model_manager.find_info_file(r["path"]) or (b + ".civitai.info")
                                with open(info_target, "w", encoding="utf-8") as f:
                                    json.dump(fi, f, ensure_ascii=False, indent=2)
                                with open(b + ".json", "w", encoding="utf-8") as f:
                                    json.dump(fs, f, ensure_ascii=False, indent=2)
                        except Exception:
                            pass
                    else:
                        r["hash"] = "计算失败"
                except civitai_api.CivitaiError as e:
                    r["hash"] = "未收录" if "404" in str(e) else "失败"
                except Exception:
                    r["hash"] = "失败"
                self.mm_progress["done"] += 1
            self.mm_progress["running"] = False
            self.mm_progress["msg"] = "校验完成"

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    # ---------------------------------------------------------------- 作业中心
    def _job_attach(self, kind, label, total, state, meta=None):
        store = getattr(self, "job_store", None)
        if store is None:
            return ""
        try:
            job = store.create(kind, label, total, meta)
        except OSError:
            return ""
        state["job_id"] = job["id"]
        getattr(self, "_job_cancel_events", {}).setdefault(job["id"], threading.Event())
        return job["id"]

    # ---------------------------------------------------------------- 操作历史
    def _ops_path(self):
        return getattr(self, "operation_journal_path", "") or ""

    def _ops_record(self, action, summary, items=None, undoable=False, extra=None):
        path = self._ops_path()
        if not path:
            return None
        try:
            return operation_journal.record(path, action, summary, items, undoable, extra)
        except OSError:
            return None

    def operations_list(self, limit=50):
        path = self._ops_path()
        if not path:
            return {"ok": True, "entries": []}
        try:
            data = operation_journal.load(path)
        except OSError as exc:
            return {"ok": False, "msg": str(exc)[:200], "entries": []}
        rows = data["entries"][::-1][:max(1, min(200, int(limit or 50)))]
        return {"ok": True, "entries": rows}

    def trash_entries(self, limit=200):
        try:
            return {"ok": True, "entries": app_trash.list_entries(config.APP_DIR, limit),
                    "available": trash_restore.available(),
                    "platform_note": "" if trash_restore.available()
                    else "当前平台只能到系统回收站还原；应用不会伪装成可自动还原"}
        except OSError as exc:
            return {"ok": False, "msg": str(exc)[:200], "entries": []}

    def trash_restore_paths(self, paths=None):
        try:
            out = app_trash.restore(config.APP_DIR, paths)
            if out.get("app_restored"):
                self._ops_record("restore", "从应用回收站还原 %d 项" % out["app_restored"],
                                 [{"old": path} for path in out.get("restored") or []], False,
                                 {"kind": "app_trash"})
            return out
        except OSError as exc:
            return {"ok": False, "msg": str(exc)[:200]}

    def trash_prune(self, keep_days=90):
        try:
            removed = app_trash.prune(config.APP_DIR, keep_days)
            return {"ok": True, "removed": removed,
                    "msg": "只清理应用侧回收站记录，系统回收站文件未改动"}
        except OSError as exc:
            return {"ok": False, "msg": str(exc)[:200]}

    def operations_clear(self):
        path = self._ops_path()
        if not path:
            return {"ok": True, "remaining": 0}
        try:
            return {"ok": True, "remaining": operation_journal.clear(path)}
        except OSError as exc:
            return {"ok": False, "msg": str(exc)[:200]}

    def operation_undo(self, entry_id):
        path = self._ops_path()
        if not path:
            return {"ok": False, "msg": "操作历史未就绪"}
        entry = operation_journal.get(path, entry_id)
        if not entry:
            return {"ok": False, "msg": "操作不存在"}
        if entry.get("undone"):
            return {"ok": False, "msg": "这次操作已经撤销过"}
        if not entry.get("undoable"):
            return {"ok": False, "msg": "这次操作不可自动撤销；删除项请到系统回收站还原"}
        action = str(entry.get("action") or "")
        items = entry.get("items") or []
        try:
            if action in ("rename", "move"):
                conflicts = [item for item in items
                             if os.path.lexists(str(item.get("old") or ""))]
                if conflicts:
                    return {"ok": False, "msg": "原位置已有同名文件，未覆盖",
                            "conflicts": conflicts[:50]}
                done, failed = [], []
                for item in items:
                    old, new = str(item.get("old") or ""), str(item.get("new") or "")
                    if not old or not new or not os.path.exists(new):
                        failed.append({"path": new, "msg": "撤销目标不存在"})
                        continue
                    ok, messages = model_manager.rename_model_bundle(new, old)
                    if ok:
                        self._relocate_model(new, old)
                        done.append(item)
                    else:
                        failed.append({"path": new, "msg": "；".join(messages or ["撤销失败"])})
                if failed:
                    operation_journal.mark(path, entry_id, False,
                                           "部分撤销失败：%d 项" % len(failed))
                    return {"ok": False, "msg": "部分撤销失败，未覆盖已成功项",
                            "done": len(done), "failed": failed[:50]}
                operation_journal.mark(path, entry_id, True)
                return {"ok": True, "msg": "已撤销 %d 项" % len(done), "done": len(done)}
            if action == "delete":
                originals = [str(item.get("old") or "") for item in items
                             if str(item.get("old") or "")]
                restored = app_trash.restore(config.APP_DIR, originals)
                if not restored.get("ok"):
                    operation_journal.mark(path, entry_id, False,
                                           restored.get("msg") or "回收站还原失败")
                    return {"ok": False, "msg": restored.get("msg") or "回收站还原失败",
                            "restored": restored.get("restored") or [],
                            "failed": restored.get("failed") or originals}
                failed = restored.get("failed") or []
                operation_journal.mark(path, entry_id, not failed,
                                       "部分还原失败：%d 项" % len(failed) if failed else "")
                return {"ok": True, "msg": restored.get("msg"),
                        "restored": restored.get("restored") or [],
                        "failed": failed}
            if action == "archive":
                originals = [str(item.get("old") or "") for item in items
                             if str(item.get("old") or "")]
                out = json.loads(self.model_archive_restore(originals, True))
                if not out.get("ok"):
                    operation_journal.mark(path, entry_id, False, str(out.get("msg") or ""))
                    return out
                operation_journal.mark(path, entry_id, True)
                return {"ok": True, "msg": out.get("msg") or "已从归档恢复"}
            return {"ok": False, "msg": "该操作不支持撤销"}
        except Exception as exc:
            operation_journal.mark(path, entry_id, False, str(exc)[:300])
            return {"ok": False, "msg": "撤销失败：%s" % str(exc)[:200]}

    def _job_gate_start(self, resource, kind, label, total, state, meta=None):
        """创建排队作业并申请资源；返回 (job_id, queued, acquired)。"""
        store = getattr(self, "job_store", None)
        scheduler = getattr(self, "job_scheduler", None)
        if store is None or scheduler is None:
            return "", False, True
        try:
            job = store.create(kind, label, total, meta, status="queued")
        except OSError:
            return "", False, True
        state["job_id"] = job["id"]
        getattr(self, "_job_cancel_events", {}).setdefault(job["id"], threading.Event())
        acquired = scheduler.acquire(resource, job["id"], kind)
        if acquired:
            try:
                store.update(job["id"], status="running")
            except OSError:
                pass
        return job["id"], not acquired, acquired

    def _job_gate_wait(self, resource, job_id, state):
        scheduler = getattr(self, "job_scheduler", None)
        if scheduler is None or not job_id:
            return True
        if scheduler.wait(resource, job_id):
            return True
        state["cancelled"] = True
        state["running"] = False
        state["msg"] = "已取消排队"
        return False

    def _job_gate_finish(self, resource, job_id, status="done", message=None, error=""):
        scheduler = getattr(self, "job_scheduler", None)
        if scheduler is not None:
            scheduler.release(resource, job_id)
        self._job_finish(job_id, status, message, error)

    def _job_event(self, job_id):
        return getattr(self, "_job_cancel_events", {}).get(str(job_id))

    def _job_pause_wait(self, job_id):
        """任务循环检查点：暂停时阻塞；取消后返回 False。"""
        if not job_id:
            return True
        scheduler = getattr(self, "job_scheduler", None)
        if scheduler is None:
            return True
        scheduler.checkpoint(job_id)
        event = self._job_event(job_id)
        return not (event is not None and event.is_set())

    def _job_finish(self, job_id, status="done", message=None, error=""):
        store = getattr(self, "job_store", None)
        if store is None or not job_id:
            return
        try:
            store.finish(job_id, status, message, error)
        except OSError:
            pass
        self._job_cancel_events.pop(str(job_id), None)

    def _job_state(self, job):
        kind = str((job or {}).get("kind") or "")
        if kind == "scan_models":
            return getattr(self, "mm_scan_state", None)
        if kind == "trial":
            state = getattr(self, "_trial_state", None) or {}
            return state.get("record")
        if kind == "reference_import":
            state = getattr(self, "_reference_import_state", None)
            if isinstance(state, dict) and str(state.get("job_id") or "") == str((job or {}).get("id") or ""):
                return state
            return None
        st = getattr(self, "mm_progress", None)
        if isinstance(st, dict) and str(st.get("job_id") or "") == str(job.get("id")):
            return st
        return None

    def _job_snapshot(self, job):
        out = dict(job)
        if out.get("status") != "running":
            return out
        st = self._job_state(out)
        if not isinstance(st, dict):
            return out
        if out.get("kind") == "trial":
            state = getattr(self, "_trial_state", None) or {}
            if state.get("running"):
                out["message"] = str(st.get("stage") or "")[:300]
                return out
            raw = str(st.get("status") or "")
            status = ("cancelled" if raw == workflow_trial.STATUS_CANCELLED else
                      "done" if raw == workflow_trial.STATUS_DONE else "failed")
            self._job_finish(out["id"], status, st.get("stage") or st.get("error") or "",
                             st.get("error") or "")
            out["status"] = status
            out["finished_at"] = int(time.time())
            return out
        if "total" in st:
            out["total"] = int(st.get("total") or 0)
        if "done" in st:
            out["done"] = int(st.get("done") or 0)
        if st.get("msg"):
            out["message"] = str(st.get("msg") or "")[:300]
        running = st.get("running", False)
        if running:
            return out
        error = str(st.get("error") or "")
        if st.get("cancelled") or (st.get("result") or {}).get("cancelled"):
            status = "cancelled"
        elif error or "失败" in str(st.get("msg") or ""):
            status = "failed"
        else:
            status = "done"
        self._job_finish(out["id"], status, out.get("message"), error)
        out["status"] = status
        out["error"] = error
        out["finished_at"] = int(time.time())
        return out

    def jobs_list(self, limit=50):
        store = getattr(self, "job_store", None)
        if store is None:
            return {"ok": True, "jobs": []}
        try:
            jobs = [self._job_snapshot(job) for job in store.list(limit)]
        except OSError as exc:
            return {"ok": False, "msg": str(exc)[:200], "jobs": []}
        return {"ok": True, "jobs": jobs}

    def job_get(self, job_id):
        store = getattr(self, "job_store", None)
        if store is None:
            return {"ok": False, "msg": "作业中心未就绪"}
        job = store.get(job_id)
        if not job:
            return {"ok": False, "msg": "作业不存在"}
        return {"ok": True, "job": self._job_snapshot(job)}

    def job_cancel(self, job_id):
        store = getattr(self, "job_store", None)
        if store is None:
            return {"ok": False, "msg": "作业中心未就绪"}
        job = store.get(job_id)
        if not job:
            return {"ok": False, "msg": "作业不存在"}
        if job.get("status") in ("done", "failed", "cancelled", "interrupted"):
            return {"ok": False, "msg": "作业已结束"}
        scheduler = getattr(self, "job_scheduler", None)
        if scheduler is not None:
            scheduler.cancel(job_id)
        event = self._job_event(job_id)
        if event is not None:
            event.set()
        kind = job.get("kind")
        if kind == "scan_models":
            scan_ev = getattr(self, "_scan_cancel", None)
            if scan_ev is not None:
                scan_ev.set()
        elif kind == "trial":
            state = getattr(self, "_trial_state", None) or {}
            if state.get("cancel"):
                state["cancel"].set()
        elif kind == "enrich":
            ev = getattr(self, "_toolbox_enrich_cancel", None)
            if ev is not None:
                ev.set()
        elif kind == "reference_import":
            ev = getattr(self, "_reference_import_cancel", None)
            if ev is not None:
                ev.set()
        return {"ok": True, "msg": "已请求取消；当前步骤返回后停止"}

    def job_pause(self, job_id):
        store = getattr(self, "job_store", None)
        scheduler = getattr(self, "job_scheduler", None)
        if store is None or scheduler is None:
            return {"ok": False, "msg": "作业中心未就绪"}
        job = store.get(job_id)
        if not job:
            return {"ok": False, "msg": "作业不存在"}
        if job.get("status") not in ("queued", "running"):
            return {"ok": False, "msg": "只有排队或运行中的作业可以暂停"}
        resource = scheduler.pause(job_id)
        if not resource:
            return {"ok": False, "msg": "作业已结束或无法暂停"}
        return {"ok": True, "msg": "已暂停；当前步骤返回后停在检查点",
                "resource": resource}

    def job_resume(self, job_id):
        store = getattr(self, "job_store", None)
        scheduler = getattr(self, "job_scheduler", None)
        if store is None or scheduler is None:
            return {"ok": False, "msg": "作业中心未就绪"}
        job = store.get(job_id)
        if not job:
            return {"ok": False, "msg": "作业不存在"}
        if job.get("status") != "paused":
            return {"ok": False, "msg": "作业没有暂停"}
        if not scheduler.resume(job_id):
            return {"ok": False, "msg": "暂停记录已失效，请重新开始任务"}
        return {"ok": True, "msg": "已恢复"}

    def _job_replay(self, job):
        """按作业类型重放；返回 (ok, msg, extra)。只被显式点击调用。"""
        kind = str(job.get("kind") or "")
        meta = job.get("meta") if isinstance(job.get("meta"), dict) else {}
        if kind == "scan_models":
            out = self.scan_models()
            return bool(out.get("started")), out.get("msg") or "", out
        if kind == "storage_scan":
            out = json.loads(self.mm_storage("scan"))
            return bool(out.get("ok")), out.get("msg") or "", out
        if kind == "enrich":
            out = json.loads(self.mm_toolbox("enrich_start", json.dumps({
                "paths": list(meta.get("paths") or []),
                "only_missing": bool(meta.get("only_missing", True)),
            })))
            return bool(out.get("ok")), out.get("msg") or "", out
        if kind == "trial":
            trial_id = str(meta.get("trial_id") or "")
            if trial_id:
                out = json.loads(self.trial_resume(trial_id))
                return bool(out.get("ok")), out.get("msg") or "", out
            payload = meta.get("payload") if isinstance(meta.get("payload"), dict) else {}
            if not payload:
                return False, "缺少上次试跑参数，只能放弃后重新发起", {}
            out = json.loads(self.trial_start(json.dumps(payload)))
            return bool(out.get("ok")), out.get("msg") or "", out
        if kind == "storage_move":
            batch_id = str(meta.get("batch_id") or meta.get("journal_id") or "")
            if not batch_id:
                return False, "缺少迁移批次，只能放弃后重新发起", {}
            if meta.get("operation") == "rollback":
                out = self._storage_move_rollback({"batch_id": batch_id, "confirm": True})
            else:
                out = self._storage_move_resume({"batch_id": batch_id})
            return bool(out.get("ok")), out.get("msg") or "", out
        if kind == "reference_import":
            out = self.reference_import_user_start({
                "author": meta.get("username") or "",
                "collection": meta.get("collection") or "",
                "nsfw": meta.get("nsfw") or "all",
                "max_count": meta.get("max_count") or 0,
            })
            return bool(out.get("ok")), out.get("msg") or ("已重新开始" if out.get("ok") else ""), out
        return False, "这类作业没有可重放的检查点，请放弃后重新发起", {}

    def job_restart(self, job_id):
        """重启后继续：按作业记录选择重放或续跑；无法恢复时明确说明。"""
        store = getattr(self, "job_store", None)
        if store is None:
            return {"ok": False, "msg": "作业中心未就绪"}
        job = store.get(job_id)
        if not job:
            return {"ok": False, "msg": "作业不存在"}
        if job.get("status") != "interrupted":
            return {"ok": False, "msg": "只有上次未完成的作业可以重新开始"}
        meta = job.get("meta") if isinstance(job.get("meta"), dict) else {}
        resumable, _mode, hint = job_store.resume_info(job.get("kind"), meta)
        if not resumable:
            return {"ok": False, "msg": hint or "这类作业不能从上次进度重放，请放弃后重新发起"}
        ok, msg, out = self._job_replay(job)
        if not ok:
            return {"ok": False, "msg": msg or "重新开始失败"}
        store.update(job_id, status="cancelled", message="已由新的同类任务接管")
        return {"ok": True, "msg": "已重新开始；旧记录保留为已接管",
                "job_id": out.get("job_id") or "", "result": out}

    def job_discard(self, job_id):
        store = getattr(self, "job_store", None)
        if store is None:
            return {"ok": False, "msg": "作业中心未就绪"}
        job = store.get(job_id)
        if not job:
            return {"ok": False, "msg": "作业不存在"}
        if job.get("status") != "interrupted":
            return {"ok": False, "msg": "只有上次未完成的作业可以放弃"}
        store.finish(job_id, "cancelled", "已放弃上次未完成任务")
        return {"ok": True, "msg": "已放弃旧记录"}

    def job_retry(self, job_id):
        store = getattr(self, "job_store", None)
        job = store.get(job_id) if store is not None else None
        if not job:
            return {"ok": False, "msg": "作业不存在"}
        ok, msg, out = self._job_replay(job)
        return {"ok": ok, "msg": msg or ("已重新开始" if ok else "该作业不支持重试"), **out}

    def jobs_clear(self):
        store = getattr(self, "job_store", None)
        if store is None:
            return {"ok": True, "remaining": 0}
        try:
            remaining = store.clear_finished()
        except OSError as exc:
            return {"ok": False, "msg": str(exc)[:200]}
        return {"ok": True, "remaining": remaining}

    def get_mm_progress(self):
        return self.mm_progress

    # ---------------- 内容索引与完整性 ----------------
    _HASH_ACTIVE = (downloader.ST_PENDING, downloader.ST_DOWNLOADING,
                    downloader.ST_RETRYING, downloader.ST_PAUSED)

    def _hash_index_path(self):
        return os.path.join(config.APP_DIR, "model_hash_index.json")

    def _hash_index_ingest(self, path, sha256):
        """下载校验通过后回填索引；索引正在跑时不抢写，返回 False 由下次索引补齐。"""
        sha = str(sha256 or "").strip().lower()
        if not model_integrity._SHA_RE.fullmatch(sha):
            return False
        roots = model_integrity.norm_roots(self._models_roots())
        real = model_integrity.norm_path(path)
        if (not roots or not model_integrity.within_roots(real, roots)
                or not model_integrity.is_weight_file(real)
                or not os.path.isfile(real)):
            return False
        try:
            st = os.stat(real)
        except OSError:
            return False
        index_path = self._hash_index_path()
        state = self._hash_state()
        with self._hash_index_lock:
            if state.get("running"):
                return False
            data, _warnings = model_integrity.load_index(index_path)
            data["entries"][real] = {
                "path": os.path.abspath(str(path)), "size": int(st.st_size),
                "mtime": int(st.st_mtime_ns), "sha256": sha, "at": int(time.time()),
            }
            data["updated_at"] = int(time.time())
            model_integrity.save_index(index_path, data)
        return True

    @staticmethod
    def _hash_new_state():
        return {"running": False, "paused": False, "total": 0, "done": 0,
                "hashed": 0, "skipped": 0, "reused": 0, "errors": [],
                "current": "", "msg": "", "started_at": 0.0, "finished_at": 0.0,
                "at": 0.0, "roots": [], "truncated": False, "rejected": [],
                "warnings": []}

    def _hash_state(self):
        st = getattr(self, "_hash_index_state", None)
        if not isinstance(st, dict):
            st = self._hash_new_state()
            self._hash_index_state = st
        if getattr(self, "_hash_index_lock", None) is None:
            self._hash_index_lock = threading.Lock()
        if getattr(self, "_hash_stop", None) is None:
            self._hash_stop = threading.Event()
        return st

    def _hash_active_paths(self):
        """在途/暂停下载会写的最终路径与 .part；索引跳过它们，避免把半成品当成品。"""
        finals, parts = set(), set()
        for task in list(getattr(self.dl, "tasks", []) or []):
            if getattr(task, "status", "") not in self._HASH_ACTIVE:
                continue
            dest = str(getattr(task, "dest_dir", "") or "")
            name = str(getattr(task, "filename", "") or "")
            if dest and name:
                final = os.path.join(dest, name)
                finals.add(model_integrity.norm_path(final))
                parts.add(model_integrity.norm_path(os.path.abspath(final) + ".part"))
            partial = getattr(task, "_partial_path", None)
            if partial:
                parts.add(model_integrity.norm_path(partial))
        return finals, parts

    def _hash_coverage(self, entries):
        rows = list(getattr(self, "model_rows", None) or [])
        total = indexed = stale = 0
        for row in rows:
            path = str(row.get("path") or "")
            if not path or not model_integrity.is_weight_file(path):
                continue
            total += 1
            entry = entries.get(model_integrity.norm_path(path))
            if not entry:
                continue
            indexed += 1
            size = int(row.get("size") or 0)
            if size and int(entry.get("size") or 0) != size:
                stale += 1
        percent = round(indexed * 100.0 / total, 1) if total else None
        return {"models": total, "indexed": indexed, "stale": stale,
                "missing": max(0, total - indexed), "percent": percent,
                "entries": len(entries)}

    def hash_index_status(self):
        """内容索引状态（只读）。契约字段：running/paused/done/total/hashed/skipped/errors/coverage/at。"""
        st = self._hash_state()
        path = self._hash_index_path()
        data, warnings = model_integrity.load_index(path)
        with self._hash_index_lock:
            snap = dict(st)
            for key in ("errors", "rejected", "roots", "warnings"):
                snap[key] = list(st.get(key) or [])
        entries = data.get("entries") or {}
        snap["index"] = {"path": path, "exists": os.path.isfile(path),
                         "entries": len(entries),
                         "updated_at": int(data.get("updated_at") or 0),
                         "roots": list(data.get("roots") or [])}
        snap["coverage"] = self._hash_coverage(entries)
        snap["at"] = int(snap.get("finished_at") or data.get("updated_at") or 0)
        snap["warnings"] = list(dict.fromkeys(warnings + snap.get("warnings", [])))
        return snap

    def model_conflicts(self):
        """只读同名冲突检测：吃 model_rows + 内容索引，不重新 walk、不重算哈希。"""
        try:
            import model_conflicts as conflicts_mod
            index_path = self._hash_index_path()
            data, index_warnings = model_integrity.load_index(index_path)
            entries = data.get("entries") or {}
            rows = []
            for row in list(getattr(self, "model_rows", None) or []):
                if not isinstance(row, dict):
                    continue
                path = str(row.get("path") or "").strip()
                if not path:
                    continue
                root = self._root_of(path)
                if root and path_util.is_within(root, path):
                    try:
                        rel = os.path.relpath(path, root)
                    except ValueError:
                        rel = os.path.basename(path)
                else:
                    rel = os.path.basename(path)
                try:
                    st = os.stat(path)
                    exists, size, mtime_ns = True, int(st.st_size), int(st.st_mtime_ns)
                except (OSError, ValueError):
                    try:
                        fallback_size = int(row.get("size") or 0)
                    except (TypeError, ValueError, OverflowError):
                        fallback_size = 0
                    exists, size, mtime_ns = False, fallback_size, 0
                entry = entries.get(model_integrity.norm_path(path))
                sha = ""
                if (entry and exists and int(entry.get("size") or 0) == size
                        and int(entry.get("mtime") or 0) == mtime_ns):
                    sha = str(entry.get("sha256") or "")
                rows.append({
                    "path": path, "name": str(row.get("name") or os.path.basename(path)),
                    "size": size, "root": root, "rel": rel, "exists": exists,
                    "sha256": sha,
                    "model_id": row.get("modelId") or row.get("model_id") or "",
                    "version_id": row.get("verId") or row.get("version_id") or "",
                })
            result = conflicts_mod.analyze(rows, index_warnings)
            result["library_ready"] = bool(rows)
            if not rows:
                result.setdefault("warnings", []).append("模型库尚未扫描，无法检测同名冲突")
            return result
        except Exception as e:
            return {"ok": False, "msg": "同名冲突检测失败: %s" % e, "groups": [],
                    "totals": {}, "truncated": {}, "warnings": [], "library_ready": False}

    # ---------------------------------------------------------------- 模型工具箱
    # 只读分析与计划（docs/model-features-v10-contract.md）。执行复用：
    # 回收站 → mm_dedupe_delete；归档 → model_archive_apply；不在这里直接删/移文件。
    def _toolbox_rows(self):
        rows = [r for r in (getattr(self, "model_rows", None) or []) if isinstance(r, dict)]
        if not rows:
            rows = [r for r in ((getattr(self, "mm_scan_state", None) or {}).get("rows") or [])
                    if isinstance(r, dict)]
        return rows

    def _toolbox_payload(self, payload):
        if isinstance(payload, str):
            try:
                return json.loads(payload or "{}")
            except ValueError:
                return {}
        return payload if isinstance(payload, (dict, list)) else {}

    def _toolbox_hashes(self):
        """新鲜内容索引 → {norm(path): sha}；过期/缺失不返回。"""
        out = {}
        try:
            data, _warnings = model_integrity.load_index(self._hash_index_path())
        except Exception:
            return out
        for entry in (data.get("entries") or {}).values():
            if not isinstance(entry, dict):
                continue
            path = str(entry.get("path") or "")
            sha = str(entry.get("sha256") or "")
            if not path or not model_integrity._SHA_RE.fullmatch(sha):
                continue
            try:
                st = os.stat(path)
            except OSError:
                continue
            if (int(entry.get("size") or 0) == int(st.st_size)
                    and int(entry.get("mtime") or 0) == int(st.st_mtime_ns)):
                out[model_integrity.norm_path(path)] = sha.lower()
        return out

    def _toolbox_enrich_targets(self, paths=None, only_missing=True):
        wanted = {os.path.normcase(os.path.abspath(str(p)))
                  for p in (paths or []) if str(p or "").strip()}
        out, skipped = [], 0
        for row in self._toolbox_rows():
            path = str(row.get("path") or "")
            if not path or not model_integrity.is_weight_file(path) or not os.path.isfile(path):
                continue
            if wanted and os.path.normcase(os.path.abspath(path)) not in wanted:
                continue
            if only_missing:
                try:
                    has_sidecar = bool(model_manager.find_info_file(path))
                except Exception:
                    has_sidecar = False
                if has_sidecar:
                    skipped += 1
                    continue
            out.append(path)
        return out, skipped

    def _toolbox_apply_info(self, path, info):
        """补全成功后同步当前行（不必重扫）。"""
        target = model_integrity.norm_path(path)
        creator = info.get("creator")
        creator = creator.get("username", "") if isinstance(creator, dict) else creator or ""
        version = info.get("version")
        version = version.get("name", "") if isinstance(version, dict) else version or ""
        for row in self._toolbox_rows():
            if model_integrity.norm_path(str(row.get("path") or "")) != target:
                continue
            row.update({
                "info": info, "civitai_name": info.get("name", ""), "author": creator,
                "ver": version, "modelId": info.get("modelId") or info.get("id") or "",
                "verId": info.get("versionId") or "", "type": info.get("type", ""),
                "base": info.get("baseModel") or info.get("base_model", ""),
                "trainedWords": info.get("trainedWords") or [],
                "has_cover": bool(row.get("has_cover") or model_manager.find_cover(path)),
            })

    def _toolbox_usage_maps(self):
        last_used, referenced = {}, set()
        try:
            report = self._model_usage_data(False, 0)
        except Exception:
            return last_used, referenced
        for item in report.get("items") or []:
            path = str(item.get("path") or "")
            if not path:
                continue
            if int(item.get("usage_count") or 0) > 0:
                referenced.add(path)
                used = int(item.get("last_used") or 0)
                if used:
                    last_used[model_integrity.norm_path(path)] = used
        return last_used, referenced

    def mm_toolbox(self, action="status", payload=None):
        """模型工具箱统一入口：只读分析 + 计划；写盘动作仍走既有确认链路。"""
        try:
            data = self._toolbox_payload(payload)
            data = data if isinstance(data, dict) else {}
            act = str(action or "status").strip().lower()
            rows = self._toolbox_rows()
            if act == "status":
                weights = [r for r in rows if model_integrity.is_weight_file(str(r.get("path") or ""))]
                with_meta = sum(1 for r in weights if r.get("modelId") or r.get("info"))
                hashes = self._toolbox_hashes()
                return json.dumps({
                    "ok": True, "models": len(rows), "weights": len(weights),
                    "with_metadata": with_meta, "missing_metadata": len(weights) - with_meta,
                    "hashed": len(hashes), "roots": self._models_roots(),
                }, ensure_ascii=False)

            if act == "risk_scan":
                if getattr(self, "mm_progress", {}).get("running"):
                    return json.dumps({"ok": False, "msg": "有其它任务在执行中，稍后再试"},
                                      ensure_ascii=False)
                if not rows:
                    return json.dumps({"ok": False, "msg": "模型库尚未扫描，请先扫描模型目录"},
                                      ensure_ascii=False)
                total = sum(1 for r in rows
                            if model_integrity.is_weight_file(str(r.get("path") or "")))
                rws = [r for r in rows if model_integrity.is_weight_file(str(r.get("path") or ""))]
                self.mm_progress = {"operation": "risk", "running": True,
                                    "total": total, "done": 0,
                                    "msg": "正在做安全扫描…", "result": None}
                st = self.mm_progress

                def work():
                    try:
                        result = model_toolbox.risk_scan(rws)
                        st["result"] = result
                        st["done"] = result.get("checked", 0)
                        st["msg"] = "安全扫描完成：%d 个权重" % result.get("checked", 0)
                    except Exception as exc:
                        st["result"] = {"ok": False, "msg": str(exc)[:200]}
                        st["msg"] = "安全扫描失败"
                    finally:
                        st["running"] = False

                threading.Thread(target=work, daemon=True).start()
                return json.dumps({"ok": True, "started": True, "total": total},
                                  ensure_ascii=False)

            if act == "conflicts_plan":
                base = self.model_conflicts()
                if not base.get("ok"):
                    return json.dumps(base, ensure_ascii=False)
                plan = model_toolbox.conflict_plan(
                    base.get("groups") or [], str(data.get("strategy") or "keep_shallow"))
                plan["conflict_totals"] = base.get("totals") or {}
                plan["library_ready"] = bool(base.get("library_ready"))
                plan["warnings"] = list(dict.fromkeys(
                    list(base.get("warnings") or []) + list(plan.get("warnings") or [])))
                return json.dumps(plan, ensure_ascii=False)

            if act == "enrich_targets":
                targets, skipped = self._toolbox_enrich_targets(
                    data.get("paths"), bool(data.get("only_missing", True)))
                return json.dumps({
                    "ok": True, "total": len(targets),
                    "targets": targets[:200], "skipped": skipped,
                }, ensure_ascii=False)

            if act == "enrich_start":
                if getattr(self, "mm_progress", {}).get("running"):
                    return json.dumps({"ok": False, "msg": "有其它任务在执行中，稍后再试"},
                                      ensure_ascii=False)
                targets, skipped = self._toolbox_enrich_targets(
                    data.get("paths"), bool(data.get("only_missing", True)))
                if not targets:
                    return json.dumps({"ok": False, "skipped": skipped,
                                       "msg": "没有需要补全元数据的模型"}, ensure_ascii=False)
                self._toolbox_enrich_cancel = threading.Event()
                cancel_ev = self._toolbox_enrich_cancel
                st = {"operation": "enrich", "running": True, "total": len(targets),
                      "done": 0, "msg": "准备补全信息…",
                      "result": {"found": 0, "missing": 0, "failed": 0,
                                 "errors": [], "cancelled": False, "skipped": skipped}}
                self.mm_progress = st
                job_id, queued, _acquired = self._job_gate_start(
                    "enrich", "enrich", "补全模型信息", len(targets), st,
                    {"paths": [str(path) for path in (data.get("paths") or [])][:2000],
                     "only_missing": bool(data.get("only_missing", True))})
                st["queued"] = queued
                lock = threading.Lock()

                def one(path):
                    if not self._job_pause_wait(job_id) or cancel_ev.is_set():
                        return
                    try:
                        res = reverse_parse.reverse_by_hash(
                            path, self.api, self.cfg,
                            translate_desc=bool(self.cfg.get("auto_translate", True)),
                            cancel_ev=cancel_ev)
                    except Exception as exc:
                        res = {"found": False, "error": str(exc)[:120]}
                    with lock:
                        if res.get("found") and res.get("info_path"):
                            try:
                                with open(res["info_path"], encoding="utf-8") as fh:
                                    info = json.load(fh)
                                self._toolbox_apply_info(path, info)
                                if self.cfg.get("download_cover", True):
                                    try:
                                        self._ensure_download_preview(path, info)
                                    except Exception:
                                        pass
                                st["result"]["found"] += 1
                            except Exception as exc:
                                st["result"]["failed"] += 1
                                if len(st["result"]["errors"]) < 20:
                                    st["result"]["errors"].append(
                                        {"file": os.path.basename(path), "msg": str(exc)[:120]})
                        elif "404" in str(res.get("error") or ""):
                            st["result"]["missing"] += 1
                        elif res.get("error") == "已取消":
                            st["result"]["cancelled"] = True
                        else:
                            st["result"]["failed"] += 1
                            if len(st["result"]["errors"]) < 20:
                                st["result"]["errors"].append(
                                    {"file": os.path.basename(path),
                                     "msg": str(res.get("error") or "未知错误")[:120]})
                        st["done"] += 1
                        st["msg"] = "补全信息 %d/%d" % (st["done"], st["total"])

                def run_all():
                    if not self._job_gate_wait("enrich", job_id, st):
                        return
                    from queue import Queue, Empty
                    queue = Queue()
                    for path in targets:
                        queue.put(path)

                    def worker():
                        while not cancel_ev.is_set():
                            try:
                                path = queue.get_nowait()
                            except Empty:
                                return
                            one(path)

                    threads = [threading.Thread(target=worker, daemon=True) for _ in range(2)]
                    for thread in threads:
                        thread.start()
                    for thread in threads:
                        thread.join()
                    if cancel_ev.is_set():
                        st["result"]["cancelled"] = True
                    st["running"] = False
                    st["msg"] = "已补全 %d 个，未收录 %d 个，失败 %d 个" % (
                        st["result"]["found"], st["result"]["missing"], st["result"]["failed"])
                    self._job_gate_finish(
                        "enrich", job_id,
                        "cancelled" if st["result"]["cancelled"] else
                        ("failed" if st["result"]["failed"] and not st["result"]["found"] else "done"),
                        st["msg"])

                threading.Thread(target=run_all, daemon=True).start()
                return json.dumps({"ok": True, "started": True, "total": len(targets),
                                   "queued": queued, "job_id": job_id,
                                   "msg": "已排队，前面任务完成后开始补全" if queued else ""},
                                  ensure_ascii=False)

            if act == "enrich_stop":
                ev = getattr(self, "_toolbox_enrich_cancel", None)
                if ev is not None:
                    ev.set()
                return json.dumps({"ok": True}, ensure_ascii=False)

            if act == "lineage":
                keep = data.get("keep", 2)
                plan = model_toolbox.retention_plan(
                    rows, keep=keep, action=str(data.get("mode") or "archive"))
                return json.dumps(plan, ensure_ascii=False)

            if act == "cold":
                last_used, referenced = ({}, set())
                if data.get("use_usage", True):
                    last_used, referenced = self._toolbox_usage_maps()
                plan = model_toolbox.cold_plan(
                    rows, days=data.get("days", 180), min_size_gb=data.get("min_size_gb", 1.0),
                    last_used=last_used, referenced=referenced)
                plan["archive_dir"] = str(self.cfg.get("archive_dir") or "")
                return json.dumps(plan, ensure_ascii=False)

            if act == "compat":
                return json.dumps(model_toolbox.compat_report(rows, self._models_roots()),
                                  ensure_ascii=False)

            if act == "compare":
                paths = [str(p) for p in (data.get("paths") or []) if str(p or "").strip()]
                if len(paths) != 2:
                    return json.dumps({"ok": False, "msg": "请选择两个模型"},
                                      ensure_ascii=False)
                found = {}
                for row in rows:
                    found[model_integrity.norm_path(str(row.get("path") or ""))] = row
                pair = [found.get(model_integrity.norm_path(p)) for p in paths]
                if not all(pair):
                    return json.dumps({"ok": False, "msg": "有模型不在当前扫描结果中"},
                                      ensure_ascii=False)
                return json.dumps(model_toolbox.compare(pair[0], pair[1]), ensure_ascii=False)

            if act == "identify":
                hashes = self._toolbox_hashes()
                items = []
                for path in [str(p) for p in (data.get("paths") or []) if str(p or "").strip()][:50]:
                    if not os.path.isfile(path):
                        items.append({"ok": False, "path": path, "msg": "文件不存在"})
                        continue
                    if model_integrity.is_weight_file(path):
                        target = model_integrity.norm_path(path)
                        row = next((r for r in rows
                                    if model_integrity.norm_path(str(r.get("path") or "")) == target),
                                   {"path": path, "name": os.path.basename(path)})
                        sha = hashes.get(target, "")
                        result = model_toolbox.identify_row(row, rows, sha=sha,
                                                           index_fresh=bool(sha))
                        result["size"] = os.path.getsize(path)
                        items.append(result)
                    else:
                        refs = model_toolbox.image_refs(path)
                        items.append({"ok": True, "path": path, "kind": "image",
                                      "refs": model_toolbox.match_refs(refs, rows)})
                return json.dumps({"ok": True, "items": items}, ensure_ascii=False)

            if act == "pack_export":
                import time as _time
                wanted = {model_integrity.norm_path(str(p)) for p in (data.get("paths") or [])
                          if str(p or "").strip()}
                selected = [r for r in rows if not wanted
                            or model_integrity.norm_path(str(r.get("path") or "")) in wanted]
                result = model_toolbox.export_pack(selected, sha_by_path=self._toolbox_hashes())
                result["json_text"] = json.dumps(result["pack"], ensure_ascii=False, indent=2)
                result["filename"] = "model-pack-%s.json" % _time.strftime("%Y%m%d-%H%M%S")
                return json.dumps(result, ensure_ascii=False)

            if act == "pack_import":
                text = data.get("text") if isinstance(data.get("text"), str) else ""
                try:
                    pack = json.loads(text or "{}")
                except ValueError:
                    return json.dumps({"ok": False, "msg": "不是有效的 JSON"},
                                      ensure_ascii=False)
                return json.dumps(model_toolbox.import_pack(pack, rows), ensure_ascii=False)

            if act == "rules_load":
                path = os.path.join(config.APP_DIR, "model_rules.json")
                text = ""
                if os.path.isfile(path):
                    try:
                        with open(path, encoding="utf-8") as fh:
                            text = fh.read()
                    except OSError:
                        text = ""
                return json.dumps({"ok": True, "exists": bool(text), "text": text},
                                  ensure_ascii=False)

            if act == "rules_plan":
                rules = data.get("rules")
                if isinstance(rules, str):
                    try:
                        rules = json.loads(rules or "{}")
                    except ValueError:
                        return json.dumps({"ok": False, "errors": ["不是有效的 JSON"],
                                           "actions": []}, ensure_ascii=False)
                last_used, referenced = self._toolbox_usage_maps()
                return json.dumps(model_toolbox.rules_plan(
                    rows, rules or {}, self._models_roots(),
                    last_used=last_used, referenced=referenced), ensure_ascii=False)

            if act == "rules_save":
                rules = data.get("rules")
                if isinstance(rules, str):
                    try:
                        rules = json.loads(rules or "{}")
                    except ValueError:
                        return json.dumps({"ok": False, "errors": ["不是有效的 JSON"]},
                                          ensure_ascii=False)
                checked, errors = model_toolbox.validate_rules(rules or {})
                if errors:
                    return json.dumps({"ok": False, "errors": errors}, ensure_ascii=False)
                path = os.path.join(config.APP_DIR, "model_rules.json")
                payload = {"version": model_toolbox.RULES_SCHEMA, "rules": checked}
                try:
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "w", encoding="utf-8", newline="") as fh:
                        json.dump(payload, fh, ensure_ascii=False, indent=2)
                except OSError as exc:
                    return json.dumps({"ok": False, "errors": ["写入失败：%s" % str(exc)[:120]]},
                                      ensure_ascii=False)
                return json.dumps({"ok": True, "count": len(checked), "path": path},
                                  ensure_ascii=False)

            if act == "rules_apply":
                rules = data.get("rules")
                if isinstance(rules, str):
                    try:
                        rules = json.loads(rules or "{}")
                    except ValueError:
                        return json.dumps({"ok": False, "errors": ["不是有效的 JSON"]},
                                          ensure_ascii=False)
                roots = self._models_roots()
                last_used, referenced = self._toolbox_usage_maps()
                plan = model_toolbox.rules_plan(
                    rows, rules or {}, roots, last_used=last_used, referenced=referenced)
                if not plan.get("ok"):
                    return json.dumps(plan, ensure_ascii=False)
                actions = [a for a in plan.get("actions") or [] if a.get("action")]
                if data.get("dry_run", True):
                    return json.dumps(plan, ensure_ascii=False)
                if not actions:
                    return json.dumps({"ok": False, "msg": "没有命中的规则"},
                                      ensure_ascii=False)
                archived, moved, failed = 0, [], []
                archive_paths = [a["path"] for a in actions if a["action"] == "archive"]
                if archive_paths:
                    out = json.loads(self.model_archive_apply(archive_paths, True))
                    if not out.get("ok"):
                        return json.dumps({"ok": False, "msg": out.get("msg") or "归档失败",
                                           "rejected": out.get("rejected") or []},
                                          ensure_ascii=False)
                    archived = int(out.get("count") or len(archive_paths))
                for action in actions:
                    if action["action"] != "move":
                        continue
                    target = str(action.get("target") or "")
                    if not target or os.path.exists(target):
                        failed.append({"path": action["path"], "msg": "目标已存在"})
                        continue
                    try:
                        os.makedirs(os.path.dirname(target), exist_ok=True)
                        ok, msgs = model_manager.rename_model_bundle(action["path"], target)
                    except OSError as exc:
                        ok, msgs = False, [str(exc)[:120]]
                    if not ok:
                        failed.append({"path": action["path"], "msg": (msgs or ["移动失败"])[0]})
                        continue
                    model_manager._log_move({
                        "time": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
                        "src": action["path"], "dest": target, "mode": "rules", "sides": [],
                    })
                    moved.append(target)
                if moved:
                    moved_src = {model_integrity.norm_path(a["path"]) for a in actions
                                 if a["action"] == "move"}
                    kept = [r for r in rows
                            if model_integrity.norm_path(str(r.get("path") or "")) not in moved_src]
                    if getattr(self, "_model_inventory", None) is not None:
                        self._model_inventory = kept
                    else:
                        self.model_rows = kept
                    self._apply_model_visibility()
                if archive_paths or moved:
                    self._mm_dirty = True
                return json.dumps({"ok": True, "archived": archived, "moved": len(moved),
                                   "failed": failed,
                                   "msg": "已归档 %d 个，移动 %d 个%s" % (
                                       archived, len(moved),
                                       ("，失败 %d 个" % len(failed)) if failed else "")},
                                  ensure_ascii=False)

            return json.dumps({"ok": False, "msg": "未知动作：%s" % act}, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "模型工具箱执行失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    # ---------------------------------------------------------------- 存储中心 / 模型索引
    def _storage_hash_entries(self):
        try:
            data, _warnings = model_integrity.load_index(self._hash_index_path())
            return data.get("entries") or {}
        except Exception:
            return {}

    def _model_index_sync(self, rows=None, prune=False):
        """同步模型索引；失败只返回错误，不打断扫描/移动主流程。"""
        try:
            source = list(self._toolbox_rows() if rows is None else rows)
            if prune:
                source = [row for row in source
                          if os.path.isfile(str(row.get("path") or ""))]
            result = model_index.sync(model_index.db_path(config.APP_DIR), source)
            result["rows"] = len(source)
            return result
        except Exception as exc:
            return {"ok": False, "msg": str(exc)[:200]}

    def _storage_status(self):
        import download_schedule
        cfg = self.cfg or {}
        window = str(cfg.get("download_schedule") or "")
        enabled = cfg.get("download_schedule_enabled") is True
        try:
            rate = max(0, int(cfg.get("download_rate_limit_kb") or 0))
        except (TypeError, ValueError, OverflowError):
            rate = 0
        state = download_schedule.schedule_state(window, enabled=enabled)
        return {
            "roots": self._models_roots(),
            "archive_dir": str(cfg.get("archive_dir") or ""),
            "schedule": {
                "enabled": enabled, "window": download_schedule.describe_window(window, enabled),
                "allowed": state["allowed"], "next_open_at": state["next_open_at"],
                "seconds_until_open": state["seconds_until_open"], "rate_kb": rate,
            },
            "index": self._index_stats_with_drift(),
        }

    def download_schedule_state(self):
        """下载页 30 秒轮询：与存储中心共用同一个窗口判定。"""
        import download_schedule
        cfg = self.cfg or {}
        window = str(cfg.get("download_schedule") or "")
        enabled = cfg.get("download_schedule_enabled") is True
        state = download_schedule.schedule_state(window, enabled=enabled)
        state.update({"enabled": enabled,
                      "window": download_schedule.describe_window(window, enabled)})
        return state

    def _index_stats_with_drift(self):
        stats = model_index.stats(model_index.db_path(config.APP_DIR))
        try:
            stats["drift"] = len(self._toolbox_rows()) - int(stats.get("count") or 0)
        except (TypeError, ValueError, OSError):
            stats["drift"] = None
        return stats

    def mm_storage(self, action="status", payload=None):
        """存储中心：扫描/迁移计划/迁移执行；索引重建与搜索。只读扫描，执行需显式确认。"""
        try:
            data = self._toolbox_payload(payload)
            data = data if isinstance(data, dict) else {}
            act = str(action or "status").strip().lower()
            if act == "status":
                return json.dumps({"ok": True, **self._storage_status()},
                                  ensure_ascii=False)
            if act == "scan":
                if getattr(self, "mm_progress", {}).get("running"):
                    return json.dumps({"ok": False, "msg": "有其它任务在执行中，稍后再试"},
                                      ensure_ascii=False)
                roots = self._models_roots()
                if not roots:
                    return json.dumps({"ok": False, "msg": "还没有可用的模型目录"},
                                      ensure_ascii=False)
                self.mm_progress = {"operation": "storage_scan", "running": True,
                                    "total": len(roots), "done": 0,
                                    "msg": "正在统计存储占用…", "result": None}
                st = self.mm_progress
                job_id, queued, _acquired = self._job_gate_start(
                    "storage", "storage_scan", "统计存储占用", len(roots), st)
                st["queued"] = queued
                cancel = self._job_event(job_id) or threading.Event()
                rows = self._toolbox_rows()
                entries = self._storage_hash_entries()
                archive_dir = str((self.cfg or {}).get("archive_dir") or "")

                def work():
                    cancelled = False
                    try:
                        if not self._job_gate_wait("storage", job_id, st):
                            return
                        st["result"] = storage_center.scan(
                            roots, rows=rows, hash_entries=entries,
                            archive_dir=archive_dir, should_stop=cancel.is_set)
                        storage_center.record_history(config.APP_DIR, st["result"].get("roots"))
                        st["result"]["forecast"] = storage_center.capacity_forecast(config.APP_DIR)
                        st["done"] = len(roots)
                        st["msg"] = "存储统计完成"
                    except storage_center.ScanCancelled:
                        cancelled = True
                        st["cancelled"] = True
                        st["result"] = {"ok": False, "cancelled": True, "msg": "已取消"}
                        st["msg"] = "存储统计已取消"
                    except Exception as exc:
                        st["result"] = {"ok": False, "msg": str(exc)[:200]}
                        st["msg"] = "存储统计失败"
                    finally:
                        st["running"] = False
                        cancelled = cancelled or bool(st.get("cancelled"))
                        self._job_gate_finish(
                            "storage", job_id, "cancelled" if cancelled else
                            ("failed" if "失败" in st["msg"] else "done"), st.get("msg"))

                threading.Thread(target=work, daemon=True).start()
                return json.dumps({"ok": True, "started": True, "total": len(roots),
                                   "queued": queued, "job_id": job_id,
                                   "msg": "已排队，前面任务完成后开始统计" if queued else ""},
                                  ensure_ascii=False)
            if act == "move_plan":
                plan = storage_center.move_plan(
                    self._toolbox_rows(), data.get("src"), data.get("dst"))
                return json.dumps(plan, ensure_ascii=False)
            if act == "tier_plan":
                usage = self._model_usage_data(False, 50)
                plan = storage_center.tier_plan(self._toolbox_rows(), usage=usage)
                return json.dumps(plan, ensure_ascii=False)
            if act == "move_apply":
                return json.dumps(self._storage_move_apply(data), ensure_ascii=False)
            if act == "move_status":
                return json.dumps(self._storage_move_status(data), ensure_ascii=False)
            if act == "move_resume":
                return json.dumps(self._storage_move_resume(data), ensure_ascii=False)
            if act == "move_rollback":
                return json.dumps(self._storage_move_rollback(data), ensure_ascii=False)

            if act == "index_stats":
                return json.dumps({"ok": True, **self._index_stats_with_drift()},
                                  ensure_ascii=False)
            if act == "index_sync":
                result = self._model_index_sync(prune=bool(data.get("prune")))
                if result.get("ok"):
                    result.update(self._index_stats_with_drift())
                    return json.dumps(result, ensure_ascii=False)
                return json.dumps(result, ensure_ascii=False)
            if act == "index_rebuild":
                rows = self._toolbox_rows()
                if not rows:
                    return json.dumps({"ok": False, "msg": "模型库尚未扫描"},
                                      ensure_ascii=False)
                result = model_index.rebuild(
                    model_index.db_path(config.APP_DIR), rows)
                result.update(model_index.stats(model_index.db_path(config.APP_DIR)))
                return json.dumps(result, ensure_ascii=False)
            if act == "index_search":
                result = model_index.search(
                    model_index.db_path(config.APP_DIR),
                    str(data.get("query") or ""),
                    filters=data.get("filters") if isinstance(data.get("filters"), dict) else {},
                    limit=data.get("limit", 50), offset=data.get("offset", 0))
                return json.dumps(result, ensure_ascii=False)
            return json.dumps({"ok": False, "msg": "未知动作：%s" % act},
                              ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "存储中心执行失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    # ---------------- 模型档案 / 工作流修复计划 / 自动化规则 ----------------
    def _automation_file(self, name):
        return os.path.join(config.APP_DIR, name)

    def _automation_row(self, path):
        target = os.path.normcase(os.path.abspath(str(path or "")))
        for row in self._toolbox_rows():
            try:
                if os.path.normcase(os.path.abspath(str(row.get("path") or ""))) == target:
                    return row
            except (OSError, ValueError):
                continue
        return None

    def model_consistency(self, payload=None):
        """只读一致性报告：哈希新鲜度、重复组、侧车与孤儿侧车。"""
        try:
            data = self._toolbox_payload(payload)
            data = data if isinstance(data, dict) else {}
            try:
                limit = max(1, min(5000, int(data.get("limit") or 500)))
            except (TypeError, ValueError):
                limit = 500
            result = model_consistency.report(
                self._toolbox_rows(), self._storage_hash_entries(),
                self._models_roots(), limit=limit)
            sidecars = sidecar_repair.plan(self._toolbox_rows(), limit=200)
            result["sidecar_candidates"] = sidecars.get("items") or []
            result["sidecar_totals"] = sidecars.get("totals") or {}
            result["path_issues"] = sidecars.get("issues") or []
            return json.dumps(result, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "一致性报告失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def model_consistency_repair(self, action="refresh_index", paths=None, confirm=False):
        """受控修复：刷新索引 / 回收孤儿侧车；不写模型字节。"""
        try:
            act = str(action or "").strip().lower()
            if act in ("refresh_index", "sync_index"):
                out = self._model_index_sync(prune=True)
                return json.dumps({"ok": bool(out.get("ok")), "msg": out.get("msg") or "索引已同步",
                                   "index": out}, ensure_ascii=False)
            if act == "archive_duplicates":
                report = model_consistency.report(
                    self._toolbox_rows(), self._storage_hash_entries(), self._models_roots())
                allowed = []
                for group in report.get("duplicates") or []:
                    group_paths = [str(path) for path in group.get("paths") or []
                                   if str(path or "")]
                    allowed.extend(group_paths[1:])
                allowed_set = {model_consistency.norm(path) for path in allowed}
                chosen = list(dict.fromkeys(str(path).strip() for path in (paths or [])
                                            if str(path or "").strip())) or                     list(dict.fromkeys(allowed))
                bad = [path for path in chosen if model_consistency.norm(path) not in allowed_set]
                if not chosen or bad:
                    return json.dumps({"ok": False, "msg": "有路径不在重复副本清单内；未执行",
                                       "rejected": bad[:50]}, ensure_ascii=False)
                if not confirm:
                    return json.dumps({"ok": False, "need_confirm": True, "paths": chosen,
                                       "msg": "会归档重复副本（保留每组第一个）；确认后才执行"},
                                      ensure_ascii=False)
                out = json.loads(self.model_archive_apply(chosen, True))
                if out.get("ok"):
                    self._ops_record("archive", "归档 %d 个重复副本" % len(chosen),
                                     [{"old": path} for path in chosen], True,
                                     {"kind": "duplicate"})
                return json.dumps(out, ensure_ascii=False)
            if act in ("sidecar_plan", "rebuild_sidecars"):
                rows = self._toolbox_rows()
                if act == "sidecar_plan":
                    return json.dumps(sidecar_repair.plan(rows), ensure_ascii=False)
                out = sidecar_repair.apply(rows, paths, bool(confirm))
                if out.get("written"):
                    self._ops_record("repair_sidecar",
                                     "重建 %d 个缺失侧车" % len(out["written"]),
                                     [{"old": path} for path in out["written"]], False,
                                     {"kind": "sidecar"})
                return json.dumps(out, ensure_ascii=False)
            if act == "trash_orphans":
                report = model_consistency.report(
                    self._toolbox_rows(), self._storage_hash_entries(), self._models_roots())
                allowed = {model_consistency.norm(path) for path in report.get("orphans") or []}
                chosen = list(dict.fromkeys(str(path).strip() for path in (paths or [])
                                            if str(path or "").strip()))
                bad = [path for path in chosen if model_consistency.norm(path) not in allowed]
                if not chosen or bad:
                    return json.dumps({"ok": False, "msg": "有路径不在孤儿侧车清单内；未执行",
                                       "rejected": bad[:50]}, ensure_ascii=False)
                if not confirm:
                    return json.dumps({"ok": False, "need_confirm": True, "paths": chosen,
                                       "msg": "会把孤儿侧车移入回收站；确认后才执行"},
                                      ensure_ascii=False)
                ok = self._trash_paths_timed(chosen)
                if ok:
                    self._ops_record("delete", "回收 %d 个孤儿侧车" % len(chosen),
                                     [{"old": path} for path in chosen], False,
                                     {"trash": "system", "kind": "orphan_sidecar"})
                return json.dumps({"ok": bool(ok),
                                   "msg": "已移入回收站" if ok else "回收站未完成，文件保留",
                                   "count": len(chosen)}, ensure_ascii=False)
            return json.dumps({"ok": False, "msg": "未知修复动作：%s" % act},
                              ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "一致性修复失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def model_dossier(self, path):
        """模型档案：版本谱系、使用画像、风险与包条目，只读。"""
        try:
            if not str(path or "").strip():
                return json.dumps({"ok": False, "msg": "模型路径为空"}, ensure_ascii=False)
            rows = self._toolbox_rows()
            if not rows:
                return json.dumps({"ok": False, "msg": "模型库尚未扫描，请先扫描模型目录"},
                                  ensure_ascii=False)
            row = self._automation_row(path) or {}
            usage = self._model_usage_data(False, model_dossier.MAX_SAMPLES)
            result = model_dossier.build(path, rows, usage=usage,
                                         risk=str(row.get("risk") or ""),
                                         hashes=self._storage_hash_entries())
            return json.dumps(result, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "模型档案生成失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def model_dossier_export(self, path, format="json"):
        """导出档案文本（JSON/Markdown）；只返回文本，不自动落盘。"""
        try:
            rows = self._toolbox_rows()
            if not rows:
                return json.dumps({"ok": False, "msg": "模型库尚未扫描，请先扫描模型目录"},
                                  ensure_ascii=False)
            row = self._automation_row(path) or {}
            usage = self._model_usage_data(False, model_dossier.MAX_SAMPLES)
            result = model_dossier.export(
                path, rows, usage=usage, format=format,
                risk=str(row.get("risk") or ""),
                hashes=self._storage_hash_entries())
            return json.dumps(result, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "档案导出失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def comfy_repair_plan(self, path):
        """工作流修复计划：复用 workflow_prepare，只出步骤，不安装、不下载。"""
        try:
            if not str(path or "").strip():
                return json.dumps({"ok": False, "msg": "工作流路径为空"}, ensure_ascii=False)
            raw = self.workflow_prepare(path)
            prepared = json.loads(raw) if isinstance(raw, str) else (raw or {})
            result = comfy_repair.plan(prepared)
            result["path"] = str(path)
            return json.dumps(result, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "修复计划生成失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def comfy_service_status(self):
        """本机 ComfyUI 运行时的安装探测、端口、归属与健康状态。"""
        try:
            import comfy_service
            return json.dumps(comfy_service.status(self.cfg or {}), ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "读取 ComfyUI 运行时失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def comfy_service_start(self, confirm=False):
        try:
            import comfy_service
            return json.dumps(comfy_service.start(self.cfg or {}, bool(confirm)),
                              ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "启动 ComfyUI 失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def comfy_service_logs(self, lines=120):
        try:
            import comfy_service
            return json.dumps(comfy_service.log_tail(self.cfg or {}, lines),
                              ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "读取日志失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def comfy_service_stop(self, confirm=False):
        try:
            import comfy_service
            return json.dumps(comfy_service.stop(self.cfg or {}, bool(confirm)),
                              ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "停止 ComfyUI 失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def _comfy_install_prepare(self, path):
        raw = self.workflow_prepare(path)
        return json.loads(raw) if isinstance(raw, str) else (raw or {})

    def comfy_install_preview(self, path):
        """受控安装预览：Manager 可执行的节点包与只能手工处理的步骤分开。"""
        try:
            import comfy_install
            if not str(path or "").strip():
                return json.dumps({"ok": False, "msg": "工作流路径为空"}, ensure_ascii=False)
            result = comfy_install.preview(self._comfy_install_prepare(path))
            result["path"] = str(path)
            return json.dumps(result, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "安装预览失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def comfy_install_execute(self, path, step_ids=None, confirm=False):
        try:
            import comfy_install
            if not str(path or "").strip():
                return json.dumps({"ok": False, "msg": "工作流路径为空"}, ensure_ascii=False)
            def download_step(step):
                items = [{"model_id": step.get("model_id") or "",
                          "version_id": step.get("version_id") or "",
                          "file_ids": list(step.get("file_ids") or [])}]
                raw = self.download_model_dependencies(items, "")
                data = json.loads(raw) if isinstance(raw, str) else (raw or {})
                return {"ok": bool(data.get("ok")),
                        "task_ids": list(data.get("task_ids") or []),
                        "msg": data.get("msg") or ""}
            result = comfy_install.execute(self.cfg or {}, self._comfy_install_prepare(path),
                                           step_ids, bool(confirm),
                                           download_fn=download_step)
            return json.dumps(result, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "受控安装失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def comfy_install_status(self, entry_id):
        try:
            import comfy_install
            return json.dumps(comfy_install.refresh(entry_id), ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "刷新安装状态失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def comfy_install_verify(self, entry_id):
        try:
            import comfy_install
            return json.dumps(comfy_install.verify(entry_id), ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "验证安装失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def comfy_install_journal(self):
        try:
            import comfy_install
            return json.dumps(comfy_install.load_journal(), ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "entries": [], "msg": str(exc)[:200]},
                              ensure_ascii=False)

    def comfy_install_rollback(self, entry_id, confirm=False):
        try:
            import comfy_install
            return json.dumps(comfy_install.rollback(entry_id, bool(confirm)),
                              ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "回滚失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def _repair_session_file(self):
        return os.path.join(config.APP_DIR, comfy_repair.SESSION_FILE)

    def repair_session_get(self, path):
        """修复勾选状态：按工作流绝对路径持久化，重开弹窗后仍保留。"""
        try:
            data = comfy_repair.load_sessions(self._repair_session_file())
            return {"ok": True, "path": str(path or ""),
                    "steps": comfy_repair.session_get(data, path)}
        except Exception as exc:
            return {"ok": False, "msg": str(exc)[:200], "steps": {}}

    def repair_session_set(self, path, step_id, status):
        try:
            file_path = self._repair_session_file()
            data = comfy_repair.load_sessions(file_path)
            entry = comfy_repair.session_set(data, path, step_id, status)
            comfy_repair.save_sessions(file_path, data)
            return {"ok": True, "updated_at": entry.get("updated_at", 0)}
        except ValueError as exc:
            return {"ok": False, "msg": str(exc)[:200]}
        except OSError as exc:
            return {"ok": False, "msg": "修复会话保存失败：%s" % str(exc)[:160]}

    def repair_session_clear(self, path):
        try:
            file_path = self._repair_session_file()
            data = comfy_repair.load_sessions(file_path)
            comfy_repair.session_clear(data, path)
            comfy_repair.save_sessions(file_path, data)
            return {"ok": True}
        except OSError as exc:
            return {"ok": False, "msg": str(exc)[:160]}

    # ---------------- 工作流试跑对照台 ----------------
    def _trial_dir(self, trial_id=""):
        root = os.path.join(config.APP_DIR, "trial_runs")
        if not trial_id:
            return root
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", str(trial_id or "")):
            return ""
        return os.path.join(root, str(trial_id))

    def _trial_begin(self, record, out_dir, client, payload, resume=False):
        """登记作业、排队并启动试跑线程；新跑与续跑共用同一套收尾逻辑。"""
        cancel = threading.Event()
        state = {"running": True, "record": record, "cancel": cancel,
                 "dir": out_dir, "client": client}
        self._trial_state = state
        meta = {"trial_id": record["id"], "payload": copy.deepcopy(payload)}
        if resume:
            meta["resume"] = True
        job_id, queued, _acquired = self._job_gate_start(
            "trial", "trial", "工作流试跑", 2, record, meta)
        record["queued"] = queued
        state["queued"] = queued

        def publish(current):
            state["record"] = json.loads(json.dumps(current, ensure_ascii=False))

        def work():
            try:
                if not self._job_gate_wait("trial", job_id, record):
                    raise workflow_trial.TrialCancelled("已取消排队")
                workflow_trial.run_pair(record, client, out_dir, cancel=cancel,
                                        on_progress=publish, resume=resume)
            except workflow_trial.TrialCancelled:
                record["status"] = workflow_trial.STATUS_CANCELLED
                record["stage"] = "cancelled"
                record["error"] = "已取消"
            except Exception as exc:
                record["status"] = workflow_trial.STATUS_FAILED
                record["stage"] = "failed"
                record["error"] = str(exc)[:400]
            finally:
                record["finished_at"] = int(time.time())
                try:
                    workflow_trial.save_record(out_dir, record)
                except OSError:
                    pass
                publish(record)
                state["running"] = False
                status = record.get("status")
                self._job_gate_finish(
                    "trial", job_id,
                    "cancelled" if status == workflow_trial.STATUS_CANCELLED else
                    ("done" if status == workflow_trial.STATUS_DONE else "failed"),
                    record.get("stage") or record.get("error") or "")
                if status == workflow_trial.STATUS_DONE:
                    try:
                        self._automation_fire("trial.done", {
                            "path": record.get("model") or "",
                            "name": os.path.basename(str(record.get("model") or "")),
                            "mtime": int(record.get("finished_at") or time.time()),
                            "info": {"type": "trial"},
                        })
                    except Exception:
                        pass

        threading.Thread(target=work, daemon=True).start()
        return state, job_id, queued

    def trial_start(self, payload=None):
        """A/B 试跑：先确认 Comfy 可用再排队；只提交标准 txt2img 图。"""
        data = self._toolbox_payload(payload)
        data = data if isinstance(data, dict) else {}
        try:
            state = getattr(self, "_trial_state", None) or {}
            if state.get("running"):
                return json.dumps({"ok": False, "msg": "已有一组试跑在进行中"},
                                  ensure_ascii=False)
            try:
                params = workflow_trial.normalize(data)
            except workflow_trial.TrialError as exc:
                return json.dumps({"ok": False, "msg": str(exc)}, ensure_ascii=False)
            model = str(data.get("path") or "").strip()
            if model and not os.path.isfile(model):
                return json.dumps({"ok": False, "msg": "模型文件不存在：%s" % model[:200]},
                                  ensure_ascii=False)
            client = workflow_trial.ComfyClient(params["base_url"])
            try:
                info = client.available()
            except workflow_trial.TrialError as exc:
                return json.dumps({"ok": False, "msg": str(exc)}, ensure_ascii=False)
            trial_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
            out_dir = self._trial_dir(trial_id)
            os.makedirs(out_dir, exist_ok=True)
            record = workflow_trial.new_record(trial_id, model, params)
            workflow_trial.save_record(out_dir, record)
            state, job_id, queued = self._trial_begin(
                record, out_dir, client, data, resume=False)
            return json.dumps({"ok": True, "id": trial_id, "dir": out_dir,
                               "devices": info.get("devices") or [],
                               "queued": queued, "job_id": job_id,
                               "params": {"a": params["a"], "b": params["b"]}},
                              ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "试跑启动失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def trial_resume(self, trial_id=""):
        """接续中断的试跑：已有图跳过，已提交 prompt 先查回，丢失才重提。"""
        try:
            state = getattr(self, "_trial_state", None) or {}
            if state.get("running"):
                return json.dumps({"ok": False, "msg": "已有一组试跑在进行中"},
                                  ensure_ascii=False)
            folder = self._trial_dir(trial_id)
            path = os.path.join(folder, "trial.json") if folder else ""
            try:
                with open(path, encoding="utf-8") as fh:
                    record = json.load(fh)
            except (OSError, ValueError):
                return json.dumps({"ok": False, "msg": "试跑记录不存在"},
                                  ensure_ascii=False)
            if not isinstance(record, dict):
                return json.dumps({"ok": False, "msg": "试跑记录格式无效"},
                                  ensure_ascii=False)
            if record.get("status") == workflow_trial.STATUS_DONE:
                return json.dumps({"ok": False, "msg": "这组试跑已经完成"},
                                  ensure_ascii=False)
            base_url = str(record.get("base_url") or "http://127.0.0.1:8188")
            client = workflow_trial.ComfyClient(base_url)
            try:
                info = client.available()
            except workflow_trial.TrialError as exc:
                return json.dumps({"ok": False, "msg": str(exc)}, ensure_ascii=False)
            record["status"] = workflow_trial.STATUS_RUNNING
            record["stage"] = "resuming"
            record["error"] = ""
            record["finished_at"] = 0
            workflow_trial.save_record(folder, record)
            _state, job_id, queued = self._trial_begin(
                record, folder, client, {"resume": True, "trial_id": trial_id},
                resume=True)
            return json.dumps({"ok": True, "id": trial_id, "dir": folder,
                               "devices": info.get("devices") or [],
                               "queued": queued, "job_id": job_id},
                              ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "继续试跑失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def trial_status(self, trial_id=""):
        try:
            state = getattr(self, "_trial_state", None) or {}
            record = state.get("record")
            if trial_id and (not record or str(record.get("id")) != str(trial_id)):
                folder = self._trial_dir(trial_id)
                path = os.path.join(folder, "trial.json") if folder else ""
                try:
                    with open(path, encoding="utf-8") as fh:
                        record = json.load(fh)
                except (OSError, ValueError):
                    return json.dumps({"ok": False, "msg": "试跑记录不存在"},
                                      ensure_ascii=False)
                return json.dumps({"ok": True, "running": False, "record": record},
                                  ensure_ascii=False)
            return json.dumps({"ok": True, "running": bool(state.get("running")),
                               "record": record or None,
                               "dir": state.get("dir") or ""}, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "试跑状态读取失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def trial_cancel(self):
        state = getattr(self, "_trial_state", None) or {}
        if not state.get("running"):
            return json.dumps({"ok": False, "msg": "没有正在运行的试跑"},
                              ensure_ascii=False)
        state["cancel"].set()
        return json.dumps({"ok": True, "msg": "已请求取消；当前请求返回后停止"},
                          ensure_ascii=False)

    def trial_runs(self):
        try:
            rows = workflow_trial.list_runs(self._trial_dir(), 20)
            state = getattr(self, "_trial_state", None) or {}
            return json.dumps({"ok": True, "rows": rows,
                               "running": bool(state.get("running"))},
                              ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "试跑记录读取失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def trial_image(self, trial_id, name):
        """读回试跑输出图（仅 trial_runs/<id>/ 下的图片）；返回 data URI。"""
        try:
            folder = self._trial_dir(trial_id)
            base = os.path.basename(str(name or ""))
            if not folder or not base or base != str(name) or base.startswith("."):
                return json.dumps({"ok": False, "msg": "图片名无效"}, ensure_ascii=False)
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", base) \
                    or os.path.splitext(base)[1].lower() not in (".png", ".jpg", ".jpeg", ".webp"):
                return json.dumps({"ok": False, "msg": "只允许读取试跑图片"}, ensure_ascii=False)
            path = os.path.join(folder, base)
            if not os.path.isfile(path):
                return json.dumps({"ok": False, "msg": "图片不存在"}, ensure_ascii=False)
            with open(path, "rb") as fh:
                data = fh.read(16 * 1024 * 1024)
            mime = "image/png" if base.lower().endswith(".png") else (
                "image/webp" if base.lower().endswith(".webp") else "image/jpeg")
            return json.dumps({"ok": True, "dataUri": "data:%s;base64,%s" % (
                mime, base64.b64encode(data).decode("ascii"))}, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "图片读取失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def mm_automation(self, action="status", payload=None):
        """自动化规则：事件 → 补全/归档/通知；计划默认干跑，执行需显式确认。"""
        try:
            data = self._toolbox_payload(payload)
            data = data if isinstance(data, dict) else {}
            act = str(action or "status").strip().lower()
            rules_path = self._automation_file("automation_rules.json")
            audit_path = self._automation_file("automation_audit.json")
            if act == "status":
                current = automation_rules.load(rules_path)
                rules, errors = automation_rules.validate(current)
                return json.dumps({
                    "ok": True, "version": automation_rules.VERSION,
                    "rules": rules, "errors": errors,
                    "events": list(automation_rules.EVENTS),
                    "actions": list(automation_rules.ACTIONS),
                    "when_keys": list(automation_rules.WHEN_KEYS),
                    "then_keys": ["action", "message", "path"],
                    "audit": self._automation_audit_rows(30),
                    "notifications": automation_rules.notifications(
                        self._automation_audit_rows(200), 50),
                }, ensure_ascii=False)
            if act == "notifications":
                return json.dumps({
                    "ok": True,
                    "rows": automation_rules.notifications(
                        self._automation_audit_rows(200), data.get("limit", 50)),
                }, ensure_ascii=False)
            if act == "export":
                source = data.get("rules")
                if not isinstance(source, dict):
                    source = automation_rules.load(rules_path)
                out = automation_rules.export(source)
                return json.dumps(out, ensure_ascii=False)
            if act == "import":
                out = automation_rules.import_text(data.get("text") or data.get("rules") or "")
                if out.get("ok"):
                    saved = automation_rules.save(rules_path, out.get("data"))
                    out.update(saved)
                    if saved.get("ok"):
                        automation_rules.audit(audit_path, {
                            "event": "rules.imported", "rule": "", "action": "import",
                            "path": "", "ok": True,
                            "msg": "%d 条规则" % int(saved.get("count") or 0)})
                return json.dumps(out, ensure_ascii=False)
            if act == "save":
                raw = data.get("rules")
                if isinstance(raw, str):
                    try:
                        raw = json.loads(raw or "{}")
                    except ValueError:
                        return json.dumps({"ok": False, "errors": ["规则不是合法 JSON"]},
                                          ensure_ascii=False)
                out = automation_rules.save(rules_path, raw)
                if out.get("ok"):
                    automation_rules.audit(audit_path, {
                        "event": "rules.saved", "rule": "", "action": "save",
                        "path": "", "ok": True, "msg": "%d 条规则" % int(out.get("count") or 0)})
                return json.dumps(out, ensure_ascii=False)
            if act == "audit":
                return json.dumps({"ok": True, "rows": self._automation_audit_rows(
                    data.get("limit", 40))}, ensure_ascii=False)
            if act in ("plan", "run"):
                event = str(data.get("event") or "download.completed")
                if event not in automation_rules.EVENTS:
                    return json.dumps({"ok": False, "errors": ["未知事件：%s" % event]},
                                      ensure_ascii=False)
                raw = data.get("rules")
                if isinstance(raw, str):
                    try:
                        raw = json.loads(raw or "{}")
                    except ValueError:
                        return json.dumps({"ok": False, "errors": ["规则不是合法 JSON"]},
                                          ensure_ascii=False)
                source = raw if isinstance(raw, dict) else automation_rules.load(rules_path)
                path = str(data.get("path") or "").strip()
                sample = data.get("sample")
                samples = data.get("samples")
                if isinstance(sample, dict):
                    plan = automation_rules.plan(source, event, sample)
                elif isinstance(samples, list):
                    plan = automation_rules.plan(source, event, {})
                    plan["actions"] = []
                    for row in samples[:200]:
                        if isinstance(row, dict):
                            plan["actions"].extend(
                                automation_rules.plan(source, event, row).get("actions") or [])
                else:
                    plan = self._automation_plan(source, event, path)
                plan["event"] = event
                if act == "plan" or not plan.get("ok"):
                    return json.dumps(plan, ensure_ascii=False)
                if not plan.get("actions"):
                    plan["msg"] = "没有规则命中"
                    return json.dumps(plan, ensure_ascii=False)
                if not data.get("confirm"):
                    plan.update({"ok": False, "need_confirm": True,
                                 "msg": "规则会真实执行（补全/归档）；确认后才继续"})
                    return json.dumps(plan, ensure_ascii=False)
                plan["results"] = self._automation_execute(plan["actions"])
                plan["ok"] = all(item.get("ok") for item in plan["results"])
                plan["msg"] = "已执行 %d 个动作" % len(plan["results"])
                return json.dumps(plan, ensure_ascii=False)
            return json.dumps({"ok": False, "msg": "未知动作：%s" % act},
                              ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "自动化执行失败：%s" % str(exc)[:200]},
                              ensure_ascii=False)

    def _automation_plan(self, source, event, path=""):
        if path:
            row = self._automation_row(path)
            if row is None:
                return {"ok": False, "msg": "模型不在当前扫描结果中，请先扫描模型库",
                        "actions": [], "errors": []}
            return automation_rules.plan(source, event, row)
        rules, errors = automation_rules.validate(source)
        if errors:
            return {"ok": False, "errors": errors, "actions": []}
        actions = []
        for row in self._toolbox_rows():
            actions.extend(automation_rules.plan(source, event, row).get("actions") or [])
            if len(actions) >= 200:
                break
        return {"ok": True, "errors": [], "actions": actions[:200],
                "truncated": len(actions) > 200}

    def _automation_execute(self, actions, allow_move=False):
        results = []
        for item in actions or []:
            if not isinstance(item, dict):
                continue
            action = str(item.get("action") or "")
            path = str(item.get("path") or "")
            entry = {"time": int(time.time()), "event": str(item.get("event") or ""),
                     "rule": str(item.get("rule") or ""), "action": action,
                     "path": path, "ok": False, "msg": ""}
            try:
                if action == "enrich":
                    if not path:
                        entry["msg"] = "没有模型路径，已跳过"
                    elif getattr(self, "mm_progress", {}).get("running"):
                        entry["msg"] = "有其它任务在执行中，已跳过"
                    else:
                        out = json.loads(self.mm_toolbox(
                            "enrich_start", {"paths": [path], "only_missing": True}))
                        entry["ok"] = bool(out.get("ok"))
                        entry["msg"] = str(out.get("msg") or
                                           ("已开始补全" if entry["ok"] else ""))[:300]
                elif action == "archive":
                    if not path:
                        entry["msg"] = "没有模型路径，已跳过"
                    else:
                        out = json.loads(self.model_archive_apply([path], True))
                        entry["ok"] = bool(out.get("ok"))
                        entry["msg"] = str(out.get("msg") or "")[:300]
                elif action == "move_to":
                    target = str(item.get("target") or "").strip()
                    if not allow_move:
                        entry["msg"] = "move_to 需要手动确认，事件触发时未执行"
                    elif not path or not os.path.isfile(path):
                        entry["msg"] = "模型文件不存在"
                    elif not target:
                        entry["msg"] = "move_to 缺少目标目录"
                    elif not any(path_util.is_within(root, target)
                                 for root in self._models_roots()):
                        entry["msg"] = "目标目录不在模型根内，已拒绝"
                    else:
                        out = self._storage_move_apply({
                            "src": os.path.dirname(path), "dst": target, "paths": [path]})
                        entry["ok"] = bool(out.get("ok"))
                        entry["msg"] = str(out.get("msg") or
                                           ("已开始移动" if entry["ok"] else "移动未开始"))[:300]
                elif action == "notify":
                    entry["ok"] = True
                    entry["msg"] = str(item.get("message") or "通知")[:300]
                else:
                    entry["msg"] = "未知动作"
            except Exception as exc:
                entry["msg"] = str(exc)[:300]
            automation_rules.audit(self._automation_file("automation_audit.json"), entry)
            results.append(entry)
        return results

    def _automation_audit_rows(self, limit=40):
        try:
            limit = max(1, min(int(limit or 40), automation_rules.MAX_AUDIT))
        except (TypeError, ValueError):
            limit = 40
        try:
            with open(self._automation_file("automation_audit.json"), encoding="utf-8") as fh:
                rows = json.load(fh)
        except (OSError, ValueError):
            rows = []
        return list(rows)[-limit:][::-1]

    def _automation_row_for_task(self, task):
        dest = os.path.join(getattr(task, "dest_dir", "") or "",
                            getattr(task, "filename", "") or "")
        row = self._automation_row(dest)
        if row is not None:
            return row
        info = task.info if isinstance(task.info, dict) else {}
        meta = info.get("meta") if isinstance(info.get("meta"), dict) else {}
        detail = meta.get("info") if isinstance(meta.get("info"), dict) else {}
        try:
            size = os.path.getsize(dest) if os.path.isfile(dest) else 0
        except OSError:
            size = 0
        return {"path": dest, "name": os.path.basename(dest),
                "civitai_name": detail.get("name") or "",
                "type": info.get("type") or detail.get("type") or "",
                "base": info.get("baseModel") or detail.get("baseModel") or "",
                "size": size, "info": detail}

    def _automation_fire(self, event, row):
        """事件钩子：同一模型同一修改时间只触发一次；失败只记日志，不影响主流程。"""
        try:
            data = automation_rules.load(self._automation_file("automation_rules.json"))
            if not isinstance(row, dict) or not row:
                return []
            plan = automation_rules.plan(data, event, row)
            if not plan.get("ok") or not plan.get("actions"):
                return []
            key = (event, os.path.normcase(str(row.get("path") or "")),
                   int(row.get("mtime") or 0))
            seen = self.__dict__.setdefault("_automation_seen", {})
            if key in seen:
                return []
            seen[key] = time.time()
            if len(seen) > 500:
                for old in sorted(seen, key=seen.get)[:100]:
                    seen.pop(old, None)
            return self._automation_execute(plan["actions"])
        except Exception as exc:
            try:
                self.log_error("automation", "规则执行失败 [%s] %s" % (event, str(exc)[:300]))
            except Exception:
                pass
            return []

    # ---------------------------------------------------------------- 迁移 2.0
    def _storage_move_journal_path(self):
        return os.path.join(config.APP_DIR, storage_center.JOURNAL_NAME)

    def _storage_move_load(self):
        return storage_center.journal_load(self._storage_move_journal_path())

    def _storage_move_save(self, doc):
        try:
            storage_center.journal_save(self._storage_move_journal_path(), doc)
        except OSError as exc:
            try:
                self.log_error("storage_move", "迁移日志写入失败：%s" % str(exc)[:200])
            except Exception:
                pass

    def _storage_move_status(self, data=None):
        data = data if isinstance(data, dict) else {}
        doc = self._storage_move_load()
        batch = storage_center.journal_batch(
            doc, str(data.get("batch_id") or ""))
        return {"ok": True, "batch": batch,
                "summary": storage_center.journal_summary(batch),
                "batches": [storage_center.journal_summary(item)
                            for item in (doc.get("batches") or [])[-5:]]}

    def _storage_move_apply(self, data):
        if getattr(self, "mm_progress", {}).get("running"):
            return {"ok": False, "msg": "有其它任务在执行中，稍后再试"}
        wanted = {os.path.normcase(os.path.abspath(str(p)))
                  for p in (data.get("paths") or []) if str(p or "").strip()}
        plan = storage_center.move_plan(
            self._toolbox_rows(), data.get("src"), data.get("dst"))
        if not plan.get("ok"):
            return plan
        items = [item for item in plan.get("items") or []
                 if item.get("ok")
                 and os.path.normcase(os.path.abspath(item["path"])) in wanted]
        if not items:
            return {"ok": False, "msg": "没有可移动的模型"}
        preflight = storage_center.move_preflight(items, data.get("dst"))
        if not preflight.get("ok"):
            return {"ok": False, "msg": preflight.get("msg") or "迁移预检未通过",
                    "blocked": preflight.get("blocked") or [],
                    "required": preflight.get("required"), "free": preflight.get("free")}
        batch_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        doc = self._storage_move_load()
        batch = storage_center.journal_new(
            batch_id, plan.get("src"), plan.get("dst"), items)
        doc.setdefault("batches", []).append(batch)
        self._storage_move_save(doc)
        return self._storage_move_start(items, batch, doc)

    def _storage_move_start(self, items, batch, doc):
        self.mm_progress = {
            "operation": "storage_move", "running": True, "journal_id": batch["id"],
            "total": len(items), "done": 0, "msg": "准备移动…", "result": None,
        }
        st = self.mm_progress
        job_id, queued, _acquired = self._job_gate_start(
            "storage", "storage_move",
            "迁移模型：%s → %s" % (batch.get("src"), batch.get("dst")),
            len(items), st, {"journal_id": batch.get("id")})
        st["queued"] = queued
        cancel = self._job_event(job_id)
        journal_path = self._storage_move_journal_path()

        def save():
            try:
                storage_center.journal_save(journal_path, doc)
            except OSError as exc:
                st["journal_warning"] = "迁移日志写入失败：%s" % str(exc)[:120]

        legacy_path = os.path.join(config.APP_DIR, "storage_move_log.json")

        def log_move(entry, ok, message=""):
            try:
                rows = []
                if os.path.isfile(legacy_path):
                    with open(legacy_path, encoding="utf-8") as fh:
                        rows = json.load(fh)
                rows.append({"time": time.strftime("%Y-%m-%d %H:%M:%S"),
                             "src": entry.get("src", ""), "dest": entry.get("target", ""),
                             "bytes": int(entry.get("size") or 0), "ok": bool(ok),
                             "msg": "" if ok else str(message or "移动失败")[:200]})
                with open(legacy_path, "w", encoding="utf-8", newline="") as fh:
                    json.dump(rows[-2000:], fh, ensure_ascii=False, indent=1)
            except Exception:
                pass

        def run():
            verified, failed = [], []
            cancelled = False
            try:
                if not self._job_gate_wait("storage", job_id, st):
                    return
                for item in items:
                    if not self._job_pause_wait(job_id):
                        cancelled = True
                        st["cancelled"] = True
                        st["msg"] = "迁移已暂停后取消，已完成项保留"
                        break
                    if cancel is not None and cancel.is_set():
                        cancelled = True
                        st["cancelled"] = True
                        st["msg"] = "迁移已取消，已完成项保留"
                        break
                    entry = next((entry for entry in batch.get("items") or []
                                  if os.path.normcase(os.path.abspath(entry.get("src") or ""))
                                  == os.path.normcase(os.path.abspath(item["path"]))), None)
                    if entry is None:
                        continue
                    st["msg"] = "移动 %s" % os.path.basename(entry["src"])
                    if entry.get("status") == "verified" and os.path.isfile(entry.get("target") or ""):
                        verified.append(entry)
                        st["done"] += 1
                        continue
                    if os.path.isfile(entry.get("target") or ""):
                        expected = int(entry.get("size") or 0)
                        try:
                            actual = os.path.getsize(entry["target"])
                        except OSError:
                            actual = -1
                        if not os.path.exists(entry["src"]) and (not expected or actual == expected):
                            storage_center.journal_mark(
                                batch, entry["src"], "verified", "目标已存在且大小一致", actual)
                            verified.append(entry)
                            log_move(entry, True, "目标已存在且大小一致")
                        else:
                            storage_center.journal_mark(
                                batch, entry["src"], "failed", "目标已存在，未覆盖")
                            failed.append(entry)
                            log_move(entry, False, "目标已存在，未覆盖")
                        st["done"] += 1
                        save()
                        continue
                    storage_center.journal_mark(batch, entry["src"], "moving", "正在移动")
                    save()
                    try:
                        ok, messages = model_manager.rename_model_bundle(
                            entry["src"], entry["target"])
                    except Exception as exc:
                        ok, messages = False, [str(exc)[:160]]
                    if ok:
                        problem = self._storage_move_verify(entry)
                        if not problem:
                            try:
                                size = os.path.getsize(entry["target"])
                            except OSError:
                                size = entry.get("size") or 0
                            storage_center.journal_mark(
                                batch, entry["src"], "verified", "", size)
                            verified.append(entry)
                        else:
                            rollback = self._storage_move_revert(entry)
                            storage_center.journal_mark(
                                batch, entry["src"], "failed", problem + rollback)
                            failed.append(entry)
                    else:
                        storage_center.journal_mark(
                            batch, entry["src"], "failed",
                            (messages or ["移动失败"])[0])
                        failed.append(entry)
                    st["done"] += 1
                    log_move(entry, entry.get("status") == "verified",
                             entry.get("msg") or "移动失败")
                    save()
                batch["status"] = ("done" if len(verified) == len(batch.get("items") or [])
                                   else "partial")
            except Exception as exc:
                batch["status"] = "partial"
                batch["error"] = str(exc)[:300]
                st["error"] = str(exc)[:300]
            finally:
                batch["updated_at"] = int(time.time())
                save()
                if verified:
                    self._archive_invalidate(
                        [entry["src"] for entry in verified], sync_index=False)
                    self._storage_move_apply_rows(verified)
                    self._model_index_sync()
                    if verified:
                        self._ops_record(
                            "move", "迁移 %d 个模型：%s → %s" % (
                                len(verified), batch.get("src"), batch.get("dst")),
                            [{"old": entry.get("src"), "new": entry.get("target")}
                             for entry in verified], True,
                            {"journal_id": batch.get("id")})
                    for entry in verified:
                        try:
                            row = self._automation_row(entry.get("target")) or {}
                            row.setdefault("mtime", int(time.time()))
                            self._automation_fire("move.done", row)
                        except Exception:
                            pass
                pending = [entry for entry in batch.get("items") or []
                           if entry.get("status") not in ("verified", "rolled_back")]
                st["result"] = {
                    "journal_id": batch.get("id"), "moved": len(verified),
                    "failed": failed, "pending": len(pending),
                    "blocked": [{"path": item.get("target"), "reason": item.get("msg")}
                                for item in pending][:50],
                }
                st["running"] = False
                if not cancelled:
                    st["msg"] = "已移动 %d 个%s%s" % (
                        len(verified),
                        ("，失败 %d 个" % len(failed)) if failed else "",
                        ("，待续跑 %d 个" % len(pending)) if pending else "")
                cancelled = cancelled or bool(st.get("cancelled"))
                self._job_gate_finish(
                    "storage", job_id, "cancelled" if cancelled else
                    ("done" if not pending and not failed else "failed"), st.get("msg"))

        threading.Thread(target=run, daemon=True).start()
        return {"ok": True, "started": True, "total": len(items), "queued": queued,
                "job_id": job_id, "journal_id": batch["id"],
                "msg": "已排队，前面任务完成后开始迁移" if queued else ""}

    def _storage_move_verify(self, entry):
        target = str(entry.get("target") or "")
        src = str(entry.get("src") or "")
        if not os.path.isfile(target):
            return "目标文件不存在"
        if src and os.path.exists(src):
            return "源文件仍存在（复制可能未完成）"
        expected = int(entry.get("size") or 0)
        if expected:
            try:
                actual = os.path.getsize(target)
            except OSError as exc:
                return "读取目标大小失败：%s" % str(exc)[:120]
            if actual != expected:
                return "目标大小不一致（期望 %d，实际 %d）" % (expected, actual)
        return ""

    def _storage_move_revert(self, entry):
        try:
            if (os.path.isfile(entry.get("target") or "")
                    and not os.path.lexists(entry.get("src") or "")):
                ok, _messages = model_manager.rename_model_bundle(
                    entry["target"], entry["src"])
                return "；已回退到源目录" if ok else "；回退失败，请检查两侧文件"
        except Exception as exc:
            return "；回退失败：%s" % str(exc)[:120]
        return ""

    def _storage_move_apply_rows(self, entries):
        mapping = {os.path.normcase(os.path.abspath(entry.get("src") or "")): entry
                   for entry in entries if isinstance(entry, dict)}
        seen = set()
        for key in ("model_rows", "_model_inventory"):
            rows = getattr(self, key, None)
            if not isinstance(rows, list) or id(rows) in seen:
                continue
            seen.add(id(rows))
            for row in rows:
                if not isinstance(row, dict):
                    continue
                key = os.path.normcase(os.path.abspath(str(row.get("path") or "")))
                entry = mapping.get(key)
                if entry:
                    row["path"] = entry["target"]
                    row["name"] = os.path.basename(entry["target"])
                    continue
                entry = next((item for item in entries if isinstance(item, dict)
                              and key == os.path.normcase(os.path.abspath(
                                  str(item.get("target") or "")))), None)
                if entry:
                    row["path"] = entry["src"]
                    row["name"] = os.path.basename(entry["src"])
        self._model_index_cache = None

    def _storage_move_resume(self, data):
        if getattr(self, "mm_progress", {}).get("running"):
            return {"ok": False, "msg": "有其它任务在执行中，稍后再试"}
        doc = self._storage_move_load()
        batch = storage_center.journal_batch(doc, str(data.get("batch_id") or ""))
        if not batch:
            return {"ok": False, "msg": "没有可续跑的迁移批次"}
        pending = [entry for entry in batch.get("items") or []
                   if entry.get("status") not in ("verified", "rolled_back")]
        if not pending:
            return {"ok": False, "msg": "这个批次没有未完成项"}
        if not data.get("confirm"):
            return {"ok": False, "need_confirm": True, "pending": len(pending),
                    "msg": "续跑会继续移动未完成项；确认后才执行"}
        missing = [entry for entry in pending
                   if not os.path.isfile(entry.get("src") or "")
                   and not os.path.isfile(entry.get("target") or "")]
        for entry in missing:
            storage_center.journal_mark(batch, entry["src"], "failed", "源与目标都不存在")
        items = [{"path": entry["src"], "target": entry["target"],
                  "size": entry.get("size") or 0}
                 for entry in pending if entry not in missing]
        if not items:
            self._storage_move_save(doc)
            return {"ok": False, "msg": "没有可续跑的文件（源与目标都不存在）"}
        return self._storage_move_start(items, batch, doc)

    def _storage_move_rollback(self, data):
        if getattr(self, "mm_progress", {}).get("running"):
            return {"ok": False, "msg": "有其它任务在执行中，稍后再试"}
        doc = self._storage_move_load()
        batch = storage_center.journal_batch(doc, str(data.get("batch_id") or ""))
        if not batch:
            return {"ok": False, "msg": "没有可回滚的迁移批次"}
        done = [entry for entry in batch.get("items") or []
                if entry.get("status") == "verified"]
        if not done:
            return {"ok": False, "msg": "这个批次没有可回滚的已完成项"}
        if not data.get("confirm"):
            return {"ok": False, "need_confirm": True, "count": len(done),
                    "msg": "回滚会把已移动的文件移回源目录；确认后才执行"}
        self.mm_progress = {"operation": "storage_rollback", "running": True,
                            "journal_id": batch.get("id"), "total": len(done),
                            "done": 0, "msg": "准备回滚…", "result": None}
        st = self.mm_progress
        job_id, queued, _acquired = self._job_gate_start(
            "storage", "storage_move", "回滚迁移批次", len(done), st,
            {"journal_id": batch.get("id"), "batch_id": batch.get("id"),
             "operation": "rollback"})
        st["queued"] = queued

        def run():
            restored, failed = [], []
            try:
                if not self._job_gate_wait("storage", job_id, st):
                    return
                for entry in done:
                    if not self._job_pause_wait(job_id):
                        break
                    st["msg"] = "回滚 %s" % os.path.basename(entry["target"])
                    if not os.path.isfile(entry.get("target") or ""):
                        storage_center.journal_mark(batch, entry["src"], "failed",
                                                    "目标已不存在，无法回滚")
                        failed.append(entry)
                    elif os.path.lexists(entry.get("src") or ""):
                        storage_center.journal_mark(batch, entry["src"], "failed",
                                                    "源位置已有同名文件，未覆盖")
                        failed.append(entry)
                    else:
                        try:
                            ok, messages = model_manager.rename_model_bundle(
                                entry["target"], entry["src"])
                        except Exception as exc:
                            ok, messages = False, [str(exc)[:120]]
                        if ok:
                            storage_center.journal_mark(batch, entry["src"], "rolled_back", "")
                            restored.append(entry)
                        else:
                            storage_center.journal_mark(
                                batch, entry["src"], "failed",
                                (messages or ["回滚失败"])[0])
                            failed.append(entry)
                    st["done"] += 1
                    self._storage_move_save(doc)
                batch["status"] = "rolled_back" if not failed else "partial"
            finally:
                batch["updated_at"] = int(time.time())
                self._storage_move_save(doc)
                self._storage_move_apply_rows(restored)
                self._archive_invalidate([], sync_index=False)
                self._model_index_sync()
                st["result"] = {"restored": len(restored), "failed": failed}
                st["running"] = False
                st["msg"] = "已回滚 %d 个%s" % (
                    len(restored), ("，失败 %d 个" % len(failed)) if failed else "")
                self._job_gate_finish("storage", job_id,
                                      "done" if not failed else "failed", st["msg"])

        threading.Thread(target=run, daemon=True).start()
        return {"ok": True, "started": True, "total": len(done), "queued": queued,
                "job_id": job_id,
                "msg": "已排队，前面任务完成后开始回滚" if queued else ""}

    def hash_index_start(self, paths=None, refresh=False):
        """启动内容索引（后台单线程只读）。paths 为空时扫配置的模型根。"""
        st = self._hash_state()
        if st.get("running"):
            return {"ok": True, "started": False, "running": True,
                    "msg": "内容索引已在运行"}
        roots = self._models_roots()
        if not roots:
            return {"ok": False, "started": False,
                    "msg": "还没有可用的模型目录，请先在设置中配置模型管理目录"}
        files, rejected, truncated = model_integrity.collect_files(paths, roots)
        if not files:
            return {"ok": False, "started": False, "msg": "没有可索引的模型文件",
                    "rejected": rejected[:50], "truncated": bool(truncated)}
        stop = threading.Event()
        self._hash_stop = stop
        with self._hash_index_lock:
            st.clear()
            st.update(self._hash_new_state())
            st.update({"running": True, "total": len(files), "roots": list(roots),
                       "started_at": time.time(), "at": time.time(),
                       "truncated": bool(truncated), "rejected": rejected[:50],
                       "msg": "准备中…"})
        threading.Thread(target=self._hash_index_worker,
                         args=(list(files), list(roots), bool(refresh), stop),
                         daemon=True).start()
        return {"ok": True, "started": True, "running": True, "total": len(files),
                "rejected": rejected[:50], "truncated": bool(truncated)}

    def hash_index_pause(self):
        st = self._hash_state()
        if not st.get("running"):
            return {"ok": False, "paused": False, "msg": "没有正在运行的内容索引"}
        self._hash_stop.set()
        with self._hash_index_lock:
            st["msg"] = "正在暂停…"
        return {"ok": True, "paused": True, "msg": "已请求暂停"}

    def _hash_index_error(self, st, path, msg):
        with self._hash_index_lock:
            errors = st.get("errors")
            if len(errors) < 200:
                errors.append({"path": path, "msg": str(msg)[:240]})
            elif len(errors) == 200:
                errors.append({"path": "", "msg": "错误过多，后续同类记录已省略"})

    def _hash_index_worker(self, files, roots, refresh, stop):
        st = self._hash_state()
        path = self._hash_index_path()
        try:
            data, warnings = model_integrity.load_index(path)
            if warnings:
                with self._hash_index_lock:
                    st["warnings"] = warnings
            _, roots_changed = model_integrity.ensure_roots_unchanged(data, roots)
            entries = data["entries"]
            dirty = bool(roots_changed)
            last_save = time.time()
            for target in files:
                if stop.is_set():
                    break
                real = model_integrity.norm_path(target)
                try:
                    pre = os.stat(target)
                except OSError as e:
                    self._hash_index_error(st, target, "无法读取文件属性：%s" % e)
                    with self._hash_index_lock:
                        st["done"] += 1
                    continue
                entry = entries.get(real)
                if (not refresh and entry
                        and int(entry.get("size") or 0) == int(pre.st_size)
                        and int(entry.get("mtime") or 0) == int(pre.st_mtime_ns)):
                    with self._hash_index_lock:
                        st["reused"] += 1
                        st["done"] += 1
                    continue
                finals, _parts = self._hash_active_paths()
                if real in finals:
                    with self._hash_index_lock:
                        st["skipped"] += 1
                        st["done"] += 1
                    continue
                with self._hash_index_lock:
                    st["current"] = os.path.basename(target)
                    st["msg"] = "正在计算：%s" % os.path.basename(target)
                try:
                    sha, _read = model_integrity.file_sha256(target, should_cancel=stop.is_set)
                except OSError as e:
                    self._hash_index_error(st, target, "哈希读取失败：%s" % e)
                    with self._hash_index_lock:
                        st["done"] += 1
                    continue
                if sha is None:          # paused mid-file
                    break
                try:
                    post = os.stat(target)
                except OSError as e:
                    self._hash_index_error(st, target, "计算后文件已消失：%s" % e)
                    with self._hash_index_lock:
                        st["done"] += 1
                    continue
                if (post.st_size != pre.st_size
                        or post.st_mtime_ns != pre.st_mtime_ns):
                    self._hash_index_error(st, target, "文件在计算期间发生变化，已跳过")
                    with self._hash_index_lock:
                        st["done"] += 1
                    continue
                entries[real] = {"path": os.path.abspath(target),
                                 "size": int(post.st_size),
                                 "mtime": int(post.st_mtime_ns),
                                 "sha256": sha, "at": int(time.time())}
                dirty = True
                with self._hash_index_lock:
                    st["hashed"] += 1
                    st["done"] += 1
                    st["current"] = ""
                if dirty and time.time() - last_save >= 2:
                    data["updated_at"] = int(time.time())
                    try:
                        model_integrity.save_index(path, data)
                        dirty = False
                        last_save = time.time()
                    except OSError as e:
                        self._hash_index_error(st, path, "索引写入失败：%s" % e)
            if dirty:
                data["updated_at"] = int(time.time())
                try:
                    model_integrity.save_index(path, data)
                except OSError as e:
                    self._hash_index_error(st, path, "索引写入失败：%s" % e)
            paused = bool(stop.is_set())
            with self._hash_index_lock:
                st["paused"] = paused
                st["running"] = False
                st["current"] = ""
                st["finished_at"] = time.time()
                st["at"] = int(st["finished_at"])
                st["msg"] = (("已暂停：已处理 %d/%d" % (st["done"], st["total"]))
                             if paused else
                             ("索引完成：%d 个文件，复用 %d，跳过 %d，错误 %d"
                              % (st["hashed"], st["reused"], st["skipped"], len(st["errors"]))))
        except Exception as e:
            self._hash_index_error(st, "", "内容索引异常退出：%s" % str(e)[:240])
            with self._hash_index_lock:
                st["running"] = False
                st["current"] = ""
                st["finished_at"] = time.time()
                st["at"] = int(st["finished_at"])
                st["msg"] = "内容索引异常退出：%s" % str(e)[:160]

    def model_integrity_report(self, paths=None):
        """只读完整性体检：不联网、不执行代码、不写/删模型文件，最多 200 个文件。"""
        roots = self._models_roots()
        if not roots:
            return {"ok": False, "msg": "还没有可用的模型目录", "items": [],
                    "summary": {"total": 0, "ok": 0, "warn": 0, "bad": 0, "unknown": 0},
                    "orphan_parts": [], "rejected": [], "warnings": []}
        warnings = []
        if not paths:
            candidates = [row.get("path") for row in (getattr(self, "model_rows", None) or [])
                          if model_integrity.is_weight_file(row.get("path"))]
            files, rejected, truncated = model_integrity.collect_files(
                candidates, roots, max_files=model_integrity.MAX_REPORT_FILES)
            if not files:
                files, rejected, truncated = model_integrity.collect_files(
                    [], roots, max_files=model_integrity.MAX_REPORT_FILES)
            part_roots = roots
        else:
            files, rejected, truncated = model_integrity.collect_files(
                paths, roots, max_files=model_integrity.MAX_REPORT_FILES)
            # 单文件/局部体检只扫这些文件所在目录：详情页每次打开都全库 walk 会拖慢界面
            part_roots = sorted({os.path.dirname(p) for p in files})
        data, index_warnings = model_integrity.load_index(self._hash_index_path())
        warnings.extend(index_warnings)
        model_integrity.prune_index(data, roots)
        entries = data.get("entries") or {}
        _finals, parts = self._hash_active_paths()
        items = [model_integrity.inspect_file(path, entries) for path in files]
        summary = {"total": len(items), "ok": 0, "warn": 0, "bad": 0, "unknown": 0}
        for item in items:
            verdict = str(item.get("verdict") or "unknown")
            summary[verdict if verdict in summary else "unknown"] += 1
        orphan_parts = model_integrity.find_part_files(part_roots, active_paths=parts)
        if truncated:
            warnings.append("一次最多体检 %d 个文件，其余未包含" % model_integrity.MAX_REPORT_FILES)
        if rejected:
            warnings.append("%d 个路径不在模型目录内或不是权重文件，已忽略" % len(rejected))
        return {"ok": True, "checked_at": int(time.time()), "roots": roots,
                "index": {"path": self._hash_index_path(), "entries": len(entries),
                          "updated_at": int(data.get("updated_at") or 0)},
                "items": items, "summary": summary, "orphan_parts": orphan_parts,
                "rejected": rejected[:50], "truncated": bool(truncated),
                "warnings": warnings}

    def library_cleanup_plan(self, paths=None, include_parts=True):
        """只读清理计划：新鲜哈希查重 + 同名冲突 + 孤儿附属/`.part`；不计算哈希、不写盘。"""
        roots = self._models_roots()
        if not roots:
            return {"ok": False, "msg": "还没有可用的模型目录", "coverage": {},
                    "duplicates": [], "conflicts": [], "orphans": [], "totals": {},
                    "warnings": []}
        rows = [row for row in (getattr(self, "model_rows", None) or [])
                if isinstance(row, dict) and row.get("path")]
        wanted = {model_integrity.norm_path(p) for p in (paths or []) if str(p or "").strip()}
        if wanted:
            rows = [row for row in rows
                    if model_integrity.norm_path(row.get("path")) in wanted]
        data, warnings = model_integrity.load_index(self._hash_index_path())
        entries = data.get("entries") or {}
        part_files = []
        if include_parts:
            if wanted:
                part_roots = sorted({os.path.dirname(str(row.get("path") or ""))
                                     for row in rows if row.get("path")})
            else:
                part_roots = roots
            _finals, active_parts = self._hash_active_paths()
            part_files = model_integrity.find_part_files(part_roots, active_paths=active_parts)
        plan = model_integrity.cleanup_plan(rows, entries, roots, part_files)
        plan["checked_at"] = int(time.time())
        plan["roots"] = list(roots)
        plan["warnings"] = list(dict.fromkeys(
            list(warnings) + list(plan.get("warnings") or [])))
        return plan

    def reclaim_preview(self, keeper="shallow", keep_paths=None):
        """跨根目录空间回收预览：内容哈希归组、保留项与 unknown；只读，不删除。"""
        try:
            import reclaim
            roots = self._models_roots()
            if not roots:
                return {"ok": False, "msg": "还没有可用的模型目录", "groups": [],
                        "totals": {}, "unknown": [], "warnings": []}
            data, warnings = model_integrity.load_index(self._hash_index_path())
            plan = reclaim.build_plan(getattr(self, "model_rows", None) or [],
                                      data.get("entries") or {}, roots,
                                      keeper=keeper if keeper in ("shallow", "newest", "oldest") else "shallow",
                                      keep_paths=keep_paths)
            plan["warnings"] = list(dict.fromkeys(
                list(warnings) + list(plan.get("warnings") or [])))
            return plan
        except Exception as exc:
            return {"ok": False, "msg": "空间回收预览失败：%s" % str(exc)[:200],
                    "groups": [], "totals": {}, "unknown": [], "warnings": []}

    def reclaim_apply(self, paths=None, confirm=False, batch_id=""):
        """把预览中选中的重复副本移入回收站；确认前不执行，失败尽力整批回滚。"""
        try:
            import reclaim
            if not confirm:
                return {"ok": False, "need_confirm": True,
                        "msg": "回收会把这些文件移入系统回收站；确认后才执行",
                        "paths": list(paths or [])}
            plan = self.reclaim_preview("shallow")
            if not plan.get("ok"):
                return plan
            batch = str(batch_id or "").strip()[:80]
            if not batch:
                batch = "reclaim-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]

            def trash_one(items):
                return self._trash_paths_timed(items, timeout=25, batch=batch)

            out = reclaim.apply_selection(plan, paths or [], trash_one,
                                           restore_one=lambda items: app_trash.restore(config.APP_DIR, items))
            out["batch_id"] = batch
            if out.get("ok") and out.get("trashed"):
                entry = operation_journal.record(
                    self.operation_journal_path, "delete",
                    "空间回收：%d 个重复副本（%s）" % (len(out["trashed"]), batch),
                    [{"old": path} for path in out["trashed"]], True,
                    {"batch": batch, "kind": "reclaim", "bytes": int(out.get("bytes") or 0)})
                out["journal_id"] = entry["id"]
                try:
                    self._hash_index_remove(out["trashed"])
                except Exception:
                    pass
            return out
        except Exception as exc:
            return {"ok": False, "msg": "空间回收失败：%s" % str(exc)[:200]}

    def reclaim_undo(self, batch_id=""):
        """按回收批次从系统回收站还原；只接受本应用记录过的批次。"""
        try:
            entries = app_trash.load(config.APP_DIR)["entries"]
            batch = str(batch_id or "").strip()
            if not batch:
                reclaims = [row for row in entries
                            if str(row.get("batch") or "").startswith("reclaim-")]
                if not reclaims:
                    return {"ok": False, "msg": "没有可撤销的空间回收批次"}
                batch = str(reclaims[-1].get("batch") or "")
            paths = [row["path"] for row in entries
                     if str(row.get("batch") or "") == batch and row.get("status") == "trashed"]
            if not paths:
                return {"ok": False, "msg": "该批次没有可还原的文件"}
            out = app_trash.restore(config.APP_DIR, paths)
            out["batch_id"] = batch
            if out.get("ok"):
                out["msg"] = "已从回收站还原 %d 个文件" % len(out.get("restored") or [])
            return out
        except Exception as exc:
            return {"ok": False, "msg": "撤销回收失败：%s" % str(exc)[:200]}

    def _hash_index_remove(self, paths):
        """回收成功后从内容索引移除，避免下一次预览把已删文件当成候选。"""
        wanted = {model_integrity.norm_path(path) for path in paths or [] if str(path or "").strip()}
        if not wanted:
            return 0
        path = self._hash_index_path()
        with self._hash_index_lock:
            data, _warnings = model_integrity.load_index(path)
            entries = data.get("entries") or {}
            removed = sum(1 for key in wanted if entries.pop(key, None) is not None)
            if removed:
                data["updated_at"] = int(time.time())
                model_integrity.save_index(path, data)
        return removed

    def get_dedupe_result(self):
        """Last completed review, independent of the shared operation progress."""
        try:
            with open(os.path.join(config.APP_DIR, "dedupe_result.json"), encoding="utf-8") as source:
                result = json.load(source)
            if isinstance(result, dict) and isinstance(result.get("groups"), list) and isinstance(result.get("model_groups"), list):
                return result
        except (OSError, ValueError, TypeError):
            pass
        return {"groups": [], "model_groups": [], "completed_at": None}

    def mm_dedupe(self, paths=None):
        """SHA256 查重（后台线程）：同哈希且多于 1 个文件的为一组。

        结果放 self.mm_progress["result"]：每组的 keep（建议保留，路径层级最浅的）与 dups（可清理）。
        删除走前端调用 rm_file（移入回收站），本方法只算不删。"""
        if not paths:
            return {"started": False, "msg": "请先选择需要查重的模型"}
        if getattr(self, "mm_progress", {}).get("running"):
            return {"started": False, "msg": "请等待当前模型操作完成后再查重"}
        rows = [r for r in self.model_rows if r["path"] in paths]
        if not rows:
            return {"started": False, "msg": "请先在模型管理页扫描模型"}
        self._mm_cancel = False
        self.mm_progress = {"operation": "dedupe", "running": True, "total": len(rows), "done": 0, "msg": "计算哈希…", "result": None}

        def work():
            import collections
            import concurrent.futures as cf
            try:
                threads = max(1, int(self.cfg.get("hash_threads", 4) or 4))
            except Exception:
                threads = 4
            roots = [os.path.abspath(r) for r in (self._models_roots() or [])]
            by_hash = collections.defaultdict(list)
            lock = threading.Lock()
            done = 0

            def one(r):
                try:
                    return r, (model_manager.compute_sha256(r["path"]) or "")
                except Exception:
                    return r, ""

            with cf.ThreadPoolExecutor(max_workers=threads) as ex:
                for r, sha in ex.map(one, rows):
                    if self._mm_cancel:                 # ★ 用户点了「停止」：取消排队中的任务并退出
                        self.mm_progress["cancelled"] = True
                        ex.shutdown(wait=False, cancel_futures=True)
                        break
                    with lock:
                        done += 1
                        self.mm_progress["done"] = done
                    if sha:
                        by_hash[sha].append(r)

            def rank(it):
                p = os.path.abspath(it["path"])
                rel = p
                for root in roots:
                    if p == root or p.startswith(root + os.sep):
                        rel = os.path.relpath(p, root)
                        break
                try:
                    size = os.path.getsize(p)
                except Exception:
                    size = 0
                # 优先保留：层级最浅（直接放在类型目录下）→ 体积大 → 路径短
                return (rel.count(os.sep), -size, len(p))

            groups = []
            for sha, items in by_hash.items():
                if len(items) < 2:
                    continue
                items = sorted(items, key=rank)
                keep = items[0]
                dups = []
                for it in items[1:]:
                    try:
                        size = os.path.getsize(it["path"])
                    except Exception:
                        size = 0
                    dups.append({"path": it["path"], "name": it.get("name") or os.path.basename(it["path"]),
                                 "dir": os.path.dirname(it["path"]), "size": size})
                try:
                    total_size = os.path.getsize(keep["path"])
                except Exception:
                    total_size = 0
                groups.append({"sha256": sha[:16], "keep": keep["path"],
                               "keep_name": keep.get("name") or os.path.basename(keep["path"]),
                               "keep_dir": os.path.dirname(keep["path"]), "size": total_size,
                               "dups": dups})
            groups.sort(key=lambda g: -sum(d["size"] for d in g["dups"]))
            waste = sum(d["size"] for g in groups for d in g["dups"])

            def fmt(n):
                for u in ("B", "KB", "MB", "GB", "TB"):
                    if n < 1024 or u == "TB":
                        return ("%d %s" % (n, u)) if u == "B" else ("%.1f %s" % (n, u))
                    n /= 1024.0

            # ---- 第二类：同模型多版本（同一 modelId 下的不同版本；不是字节重复，但旧版通常是冗余的）----
            self.mm_progress["msg"] = "整理同模型新旧版本…"
            model_groups = []
            api = getattr(self, "api", None)
            api_calls = 0
            try:
                by_model = collections.defaultdict(dict)      # modelId -> {versionId: [rows]}
                for r in rows:
                    mid = str(r.get("modelId") or "").strip()
                    if not mid:
                        continue                                  # 没有 C 站身份的（如 HF 下载）跳过
                    vid = str(r.get("verId") or "").strip() or ("file:" + r["path"])
                    by_model[mid].setdefault(vid, []).append(r)
                for mid, vers in by_model.items():
                    if len(vers) < 2:                             # 只有「同模型、多个版本」才处理
                        continue
                    items = []
                    for vid, rs in vers.items():
                        rs = sorted(rs, key=rank)                 # 每版取一份代表（层级最浅）
                        rep = rs[0]
                        try:
                            size = os.path.getsize(rep["path"])
                        except Exception:
                            size = 0
                        real_vid = "" if vid.startswith("file:") else vid
                        items.append({"version_id": vid, "path": rep["path"],
                                      "name": rep.get("name") or os.path.basename(rep["path"]),
                                      "dir": os.path.dirname(rep["path"]), "size": size,
                                      "ver": rep.get("ver") or "", "base": rep.get("base") or "",
                                      "mtime": rep.get("mtime") or 0, "copies": len(rs),
                                      "url": self._site_url(mid, real_vid)})
                    # 版本新旧排序：优先 C 站版本列表顺序（最新在前），拿不到就用文件时间
                    order = {}
                    m = None
                    if api is not None and api_calls < 60:
                        api_calls += 1
                        try:
                            m = api.get_model(mid)
                            for i, v in enumerate((m or {}).get("modelVersions") or []):
                                order[str(v.get("id"))] = i
                        except Exception:
                            m = None
                    if order:
                        items.sort(key=lambda it: order.get(it["version_id"], 10 ** 6))
                    else:
                        items.sort(key=lambda it: -(it["mtime"] or 0))
                    keep, olds = items[0], items[1:]
                    mname = keep.get("name") or ""
                    if m:
                        mname = m.get("name") or mname
                    model_groups.append({"model_id": mid, "model_name": mname,
                                         "url": self._site_url(mid),
                                         "keep": keep, "olds": olds, "count": len(items)})
                model_groups.sort(key=lambda g: -sum(o["size"] for o in g["olds"]))
            except Exception:
                model_groups = []

            self.mm_progress["result"] = groups
            self.mm_progress["model_groups"] = model_groups
            snapshot = {"groups": groups, "model_groups": model_groups, "completed_at": time.time(), "paths": [r["path"] for r in rows]}
            target = os.path.join(config.APP_DIR, "dedupe_result.json")
            temporary = target + "." + uuid.uuid4().hex + ".tmp"
            try:
                os.makedirs(config.APP_DIR, exist_ok=True)
                with open(temporary, "w", encoding="utf-8") as output:
                    json.dump(snapshot, output, ensure_ascii=False)
                os.replace(temporary, target)
            except OSError:
                self.mm_progress["cache_warning"] = "查重结果未能保存到本地"
            finally:
                try:
                    if os.path.exists(temporary):
                        os.remove(temporary)
                except OSError:
                    pass
            self.mm_progress["running"] = False
            waste_all = waste + sum(o["size"] for g in model_groups for o in g["olds"])
            parts = []
            if groups:
                parts.append("%d 组完全相同" % len(groups))
            if model_groups:
                parts.append("%d 组同模型多版本" % len(model_groups))
            self.mm_progress["msg"] = (("查重完成：%s（可清理约 %s）" % ("、".join(parts), fmt(waste_all)))
                                       if parts else "查重完成：没有发现重复或冗余的模型 ✅")

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    # ---------------- 更新检测（只提示，绝不自动下载）----------------
    def _wl_path(self):
        return os.path.join(config.APP_DIR, "update_whitelist.json")

    def _load_wl(self):
        """更新白名单：{model_id: 模型名}，名单里的模型不再提示更新"""
        try:
            with open(self._wl_path(), "r", encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict):
                return {str(k): str(v or "") for k, v in (d.get("model_ids") or {}).items()}
        except Exception:
            pass
        return {}

    def _save_wl(self, d):
        try:
            with open(self._wl_path(), "w", encoding="utf-8", newline="") as f:
                json.dump({"model_ids": d}, f, ensure_ascii=False, indent=1)
        except Exception:
            pass

    def _wl(self):
        if getattr(self, "_wl_cache", None) is None:
            self._wl_cache = self._load_wl()
        return self._wl_cache

    def get_system_accent(self):
        """读取 Windows 个性化主题色（AccentColorMenu / ColorizationColor，ABGR）→ #RRGGBB；失败回默认蓝"""
        import winreg
        def _conv(v):
            r, g, b = v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF
            if r + g + b < 30:      # 无效/全黑 → 视为未设置
                return None
            return "#%02X%02X%02X" % (r, g, b)
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Software" + chr(92) + "Microsoft" + chr(92) + "Windows" + chr(92) + "CurrentVersion" + chr(92) + "Explorer" + chr(92) + "Accent")
            try:
                v, _ = winreg.QueryValueEx(k, "AccentColorMenu")
            finally:
                winreg.CloseKey(k)
            c = _conv(int(v))
            if c:
                return c
        except Exception:
            pass
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM")
            try:
                v, _ = winreg.QueryValueEx(k, "ColorizationColor")
            finally:
                winreg.CloseKey(k)
            c = _conv(int(v))
            if c:
                return c
        except Exception:
            pass
        return "#0078D4"

    def get_update_whitelist(self):
        wl = self._wl()
        return {"count": len(wl), "items": [{"model_id": k, "name": v} for k, v in wl.items()]}

    def save_update_whitelist(self, entries, expected_ids=None):
        """Apply a complete chooser draft atomically; cancellation never calls this."""
        if not isinstance(entries, list) or len(entries) > 10000:
            return {"ok": False, "msg": "白名单数据格式无效"}
        chosen = {}
        for item in entries:
            if not isinstance(item, dict): return {"ok": False, "msg": "白名单条目无效"}
            mid = str(item.get("model_id") or "").strip()
            if not re.fullmatch(r"[1-9][0-9]{0,19}", mid):
                return {"ok": False, "msg": "模型缺少有效的 C站 modelId"}
            chosen[mid] = str(item.get("name") or "").strip()[:300]
        current = self._wl()
        if expected_ids is not None and (not isinstance(expected_ids, list) or set(map(str, expected_ids)) != set(current)):
            return {"ok": False, "msg": "白名单已在其他窗口改变，请重新打开后再保存"}
        if not config._save_json_atomic(self._wl_path(), {"model_ids": chosen}):
            return {"ok": False, "msg": "白名单保存失败，原设置没有变更"}
        self._wl_cache = chosen
        items = self._updates.get("items") or {}
        self._updates["items"] = {p: record for p, record in items.items() if str(record.get("model_id") or "") not in chosen}
        try: cache_saved = bool(self._save_updates(self._updates))
        except Exception: cache_saved = False
        return {"ok": True, "count": len(chosen), "cache_saved": cache_saved,
                "msg": "更新白名单已保存，移出的模型将在下次检查时重新提示" if cache_saved else "白名单已保存；旧结果缓存未写入，重新检查后会刷新"}

    def add_update_whitelist(self, model_id, name=""):
        mid = str(model_id or "").strip()
        if not mid:
            return {"ok": False, "msg": "缺少 modelId"}
        wl = self._wl()
        wl[mid] = str(name or "").strip()
        self._save_wl(wl)
        # 立刻从最近一次结果里剔除（不用重查）
        items = self._updates.get("items") or {}
        for p in list(items.keys()):
            if str((items.get(p) or {}).get("model_id") or "") == mid:
                items.pop(p, None)
        self._save_updates(self._updates)
        return {"ok": True, "msg": "已加入更新白名单，以后不再提醒这个模型"}

    def remove_update_whitelist(self, model_id):
        mid = str(model_id or "").strip()
        wl = self._wl()
        wl.pop(mid, None)
        self._save_wl(wl)
        return {"ok": True, "msg": "已移出白名单：下次检查会重新提示"}

    def _hash_index_entries_for(self, sha256):
        """按内容哈希查本地索引；索引按 mtime 缓存，避免每次入队都读整份 JSON。"""
        sha = str(sha256 or "").strip().lower()
        if not sha:
            return []
        path = self._hash_index_path()
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return []
        cache = getattr(self, "_dup_hash_cache", None)
        if not isinstance(cache, dict) or cache.get("mtime") != mtime:
            import model_integrity
            data, _warnings = model_integrity.load_index(path)
            by_sha = {}
            for rec in (data.get("entries") or {}).values():
                key = str(rec.get("sha256") or "").lower()
                if key:
                    by_sha.setdefault(key, []).append(rec)
            cache = {"mtime": mtime, "by_sha": by_sha}
            self._dup_hash_cache = cache
        return list(cache.get("by_sha", {}).get(sha) or [])

    def _download_duplicate(self, version_id, file_id, sha256, filename, dest_dir):
        """入队前查重：目标文件 / 队列 / 下载历史 / 模型库 / 内容哈希索引。

        只读，不计算大文件哈希。命中返回 {kind, path, source, ...}；没有命中返回 None。
        `kind=target` 表示计划落点已有同名文件（版本未知，仍按「不覆盖」跳过）。
        """
        try:
            vid = str(version_id or "").strip()
            fid = str(file_id or "").strip()
            sha = str(sha256 or "").strip().lower()
            fn = str(filename or "").strip()
            dest = os.path.abspath(dest_dir) if dest_dir else ""
            if dest and fn:
                target = os.path.join(dest, fn)
                if os.path.isfile(target):
                    return {"kind": "target", "path": target, "source": "target",
                            "version_known": False}
            busier = ("pending", "downloading", "paused", "retrying")
            for t in list(self.dl.tasks):
                if getattr(t, "status", "") not in busier:
                    continue
                info = t.info or {}
                meta = (info.get("meta") or {}).get("info") or {}
                tvid = str(info.get("version_id") or meta.get("id") or "")
                tfid = str(info.get("fileId") or "")
                tsha = str(getattr(t, "expected_sha256", "") or "").lower()
                same_name = bool(fn) and t.filename == fn
                same_version = bool(vid) and tvid == vid
                same_file = (not fid) or (not tfid) or fid == tfid
                if (same_name and (not vid or same_version)) or (same_version and same_file and same_name):
                    return {"kind": "queue", "path": os.path.join(t.dest_dir or "", t.filename),
                            "source": "queue", "task_id": t.id, "status": t.status,
                            "version_known": same_version}
                if sha and tsha == sha:
                    return {"kind": "queue", "path": os.path.join(t.dest_dir or "", t.filename),
                            "source": "queue", "task_id": t.id, "status": t.status,
                            "version_known": same_version}
            for row in self.dl.get_history():
                if row.get("status") != "done":
                    continue
                path = row.get("file_path") or os.path.join(row.get("dest_dir") or "",
                                                            row.get("filename") or "")
                if not path or not os.path.isfile(path):
                    continue
                rvid = str(row.get("version_id") or "")
                rsha = {str(row.get("actual_sha256") or "").lower(),
                        str(row.get("expected_sha256") or "").lower()}
                same_name = bool(fn) and str(row.get("filename") or "") == fn
                same_version = bool(vid) and rvid == vid
                if (same_version and same_name) or (sha and sha in rsha):
                    return {"kind": "history", "path": path, "source": "history",
                            "task_id": row.get("id") or "", "version_known": same_version}
            for row in list(getattr(self, "model_rows", None) or []):
                path = str(row.get("path") or "")
                if not path or not os.path.isfile(path):
                    continue
                if fn and os.path.basename(path) != fn:
                    continue
                rvid = str(row.get("verId") or "")
                if vid and rvid == vid:
                    return {"kind": "library", "path": path, "source": "library",
                            "version_known": True}
            if sha:
                for rec in self._hash_index_entries_for(sha):
                    path = str(rec.get("path") or "")
                    if path and os.path.isfile(path):
                        return {"kind": "library", "path": path, "source": "hash_index",
                                "version_known": False}
        except Exception:
            pass
        return None

    @staticmethod
    def _download_duplicate_msg(dup):
        kind = (dup or {}).get("kind")
        path = str((dup or {}).get("path") or "")
        name = os.path.basename(path) if path else "同名文件"
        if kind == "queue":
            return "这个版本/文件已经在下载队列里了（状态 %s），没有重复添加" % (
                (dup or {}).get("status", ""))
        if kind == "target":
            return "目标文件夹已有同名文件：%s（未覆盖；要重新下载请先删除或改名）" % name
        if kind == "history":
            return "下载历史里已有这个文件：%s（要重新下载请先删除它）" % (path or name)
        return "本地已有这个文件：%s（未重复下载；要重新下载请先删除或改名）" % (path or name)

    def _dup_in_queue(self, version_id, sha256, filename, dest_dir):
        """该版本是否已经在下载队列里（等待中/下载中/已暂停/等待重试）——防重复点击下好几遍。

        注意不能用 URL 判：task.url 是带签名的 CDN 链接，每次解析都不一样。
        用三个稳定标识任一命中即算重复：C 站版本 id、文件 SHA256、目标文件名+目录。
        """
        try:
            dest = os.path.abspath(dest_dir) if dest_dir else ""
            for t in self.dl.tasks:
                if t.status not in ("pending", "downloading", "paused", "retrying"):
                    continue
                info = t.info or {}
                meta = (info.get("meta") or {}).get("info") or {}
                tvid = str(info.get("version_id") or meta.get("id") or "")
                if version_id and tvid == str(version_id):
                    return t
                if sha256 and getattr(t, "expected_sha256", "") and t.expected_sha256 == sha256:
                    return t
                if filename and t.filename == filename:
                    if (not dest) or os.path.abspath(t.dest_dir or "") == dest:
                        return t
        except Exception:
            pass
        return None

    def _mark_replace_old(self, task_id, old_path):
        """记下「这次下载是某文件的更新」：下载完成时按设置决定旧版保留还是移入回收站"""
        if not task_id or not old_path:
            return
        try:
            for t in self.dl.tasks:
                if t.id == task_id:
                    t.info = t.info or {}
                    t.info["replace_old"] = old_path
                    try:
                        self.dl.save_tasks()
                    except Exception:
                        pass
                    return
        except Exception:
            pass

    def mm_download_version(self, path, version_id):
        """下载指定模型文件的某一具体版本（更新页面里点某一版）"""
        p = (path or "").strip()
        vid = str(version_id or "").strip()
        if not (p and vid):
            return {"ok": False, "msg": "参数不完整"}
        it = (self._updates.get("items") or {}).get(p) or {}
        mid = str(it.get("model_id") or "")
        if not mid:      # 兜底：从侧车文件里读 modelId
            try:
                info_path = model_manager.find_info_file(p)
                if info_path:
                    with open(info_path, "r", encoding="utf-8") as f:
                        d = json.load(f)
                    mid = str(d.get("modelId") or d.get("model_id") or "")
            except Exception:
                mid = ""
        if not mid:
            return {"ok": False, "msg": "找不到该文件对应的 C 站模型（可先跑一次反向解析）"}
        try:
            item = self._enqueue_one(self._site_url(mid, vid), dest_dir=os.path.dirname(p), skip_if_exists=True)
        except Exception as e:
            return {"ok": False, "msg": str(e)[:150]}
        if not item.get("ok"):
            return {"ok": False, "msg": item.get("msg") or "入队失败", "skipped": bool(item.get("skipped"))}
        self._mark_replace_old(item.get("task_id"), p)
        ver = next((v for v in (it.get("ver_list") or []) if str(v.get("id")) == vid), None) or {}
        rec = dict(it, model_id=mid, local_version=it.get("local_version") or "")
        self._record_update_journal(item, p, rec, vid, ver.get("name") or it.get("latest_name") or "",
                                    self._site_url(mid, vid), ver.get("base") or it.get("latest_base") or "",
                                    ver.get("size"))
        return {"ok": True, "msg": "已加入下载队列：%s" % (item.get("msg") or "")}

    def _cleanup_path_reason(self, path, roots):
        """清理只允许模型根内的权重、已知附属、`.part` 与 `.images` 目录。"""
        text = str(path or "").strip()
        if not text:
            return "路径为空"
        roots = model_integrity.norm_roots(roots)
        try:
            real = model_integrity.norm_path(text)
        except (OSError, ValueError):
            return "路径无效"
        if not model_integrity.within_roots(real, roots):
            return "不在已配置的模型目录内"
        if model_integrity._is_reparse(real):
            return "路径是符号链接或 junction"
        if not os.path.exists(real):
            return "文件不存在"
        if os.path.isdir(real):
            return "" if real.casefold().endswith(".images") else "目录不是 .images"
        if model_integrity.is_weight_file(real):
            return ""
        if real.casefold().endswith(".part"):
            return ""
        if any(real.casefold().endswith(suffix.casefold())
               for suffix in model_integrity.SIDECAR_SUFFIXES):
            return ""
        return "文件类型不允许清理"

    def recycle_orphan_parts(self, paths):
        """只回收模型根内、当前不在途的 `.part`；任一非法路径整批拒绝。"""
        ps = list(dict.fromkeys(str(p).strip() for p in (paths or [])
                                if str(p or "").strip()))
        if not ps:
            return {"ok": False, "msg": "没有要清理的临时文件"}
        roots = model_integrity.norm_roots(self._models_roots())
        if not roots:
            return {"ok": False, "msg": "还没有可用的模型目录，拒绝清理"}
        _finals, active_parts = self._hash_active_paths()
        active = {model_integrity.norm_path(p) for p in active_parts}
        rejected = []
        for text in ps:
            real = model_integrity.norm_path(text)
            reason = ""
            if not text.lower().endswith(".part"):
                reason = "只允许清理 .part 临时文件"
            elif not model_integrity.within_roots(real, roots):
                reason = "不在已配置的模型目录内"
            elif model_integrity._is_reparse(real):
                reason = "路径是符号链接或 junction"
            elif not os.path.isfile(real):
                reason = "文件不存在"
            elif real in active:
                reason = "文件仍在下载/索引中"
            if reason:
                rejected.append({"path": text, "reason": reason})
        if rejected:
            return {"ok": False, "rejected": rejected[:50],
                    "msg": "有 %d 个临时文件不能清理；未执行任何操作" % len(rejected)}
        return self.mm_dedupe_delete(ps)

    def mm_dedupe_delete(self, paths):
        """把勾选的文件移入回收站（后台执行 + 逐个进度 + 单文件超时保护）。

        为什么不在前端逐个 await rm_file：SHFileOperation 在个别文件上会死锁（实测 15 个文件
        删到最后一个卡死，CPU 却空闲），前端的 await 永远不回 → 整个弹窗"卡住"。
        这里改成后台线程 + 每文件 join(25s)：卡住的那个只算失败，流程照常走完并报告。
        """
        ps = list(dict.fromkeys(str(p).strip() for p in (paths or [])
                                if str(p or "").strip()))
        if not ps:
            return {"ok": False, "msg": "没有要清理的文件"}
        roots = model_integrity.norm_roots(self._models_roots())
        if not roots:
            return {"ok": False, "msg": "还没有可用的模型目录，拒绝清理"}
        rejected = []
        for p in ps:
            reason = self._cleanup_path_reason(p, roots)
            if reason:
                rejected.append({"path": p, "reason": reason})
        if rejected:
            return {"ok": False, "rejected": rejected[:50],
                    "msg": "有 %d 个路径不在模型目录或类型不允许；未执行任何清理"
                           % len(rejected)}
        if self.mm_progress.get("running"):
            return {"ok": False, "msg": "有其它任务在执行中（扫描/查重/更新），稍后再试"}
        self.mm_progress = {"running": True, "total": len(ps), "done": 0,
                            "msg": "准备移入回收站…", "result": []}
        st = self.mm_progress

        def _trash_paths(paths_list, timeout):
            """在受控线程里做回收操作：返回 (是否成功, 是否超时)。超时的线程留它去，流程继续。"""
            res = {"v": False}

            def _do():
                try:
                    if posix_compat.IS_WINDOWS:
                        from gui import _recycle_to_trash
                        res["v"] = bool(_recycle_to_trash(paths_list))
                    else:
                        res["v"] = bool(posix_compat.trash(paths_list))
                except Exception:
                    res["v"] = False

            th = threading.Thread(target=_do, daemon=True)
            th.start()
            th.join(timeout=timeout)
            return res["v"], th.is_alive()

        def work():
            okn, fails = 0, []
            for i, p in enumerate(ps):
                st["msg"] = "移入回收站 %d/%d：%s" % (i + 1, len(ps), os.path.basename(p)[:44])
                if not os.path.exists(p):          # 已被删掉（重复点击/手动删过）→ 主文件视为成功，顺手清孤儿附属文件
                    okn += 1
                    try:
                        if not p.lower().endswith(".part"):
                            d = os.path.dirname(p)
                            b = os.path.splitext(os.path.basename(p))[0]
                            orphan = [os.path.join(d, b + s) for s in
                                      (".preview.png", ".preview.jpg", ".preview.webp", ".txt", ".json",
                                       ".civitai.info", _COMMENTS_SIDECAR_SUFFIX)
                                      if os.path.exists(os.path.join(d, b + s))]
                            if orphan:
                                _trash_paths(orphan, 15)
                    except Exception:
                        pass
                    st["done"] = i + 1
                    continue
                try:
                    good, timed_out = _trash_paths([p], 25)
                except Exception:
                    good, timed_out = False, False
                if timed_out:
                    fails.append({"file": os.path.basename(p),
                                  "msg": "系统回收操作超时被跳过（文件可能被占用，或被网盘等外壳扩展挂住；可在资源管理器里手动删除）"})
                elif good:
                    okn += 1
                    # 附属文件（预览图/元数据）一并回收；.part 的基名是成品模型名，不能顺带清侧车
                    try:
                        if not p.lower().endswith(".part"):
                            d = os.path.dirname(p)
                            b = os.path.splitext(os.path.basename(p))[0]
                            side = [os.path.join(d, b + s) for s in
                                    (".preview.png", ".preview.jpg", ".preview.webp", ".txt", ".json",
                                     ".civitai.info", _COMMENTS_SIDECAR_SUFFIX)
                                    if os.path.exists(os.path.join(d, b + s))]
                            if side:
                                _trash_paths(side, 15)
                    except Exception:
                        pass
                else:
                    fails.append({"file": os.path.basename(p), "msg": "移入回收站失败"})
                st["done"] = i + 1
            st["running"] = False
            st["result"] = fails
            st["msg"] = ("已移入回收站 %d/%d 个%s" % (okn, len(ps), ("，%d 个失败" % len(fails)) if fails else ""))

        threading.Thread(target=work, daemon=True).start()
        return {"ok": True, "started": True, "total": len(ps), "msg": "开始清理 %d 个文件" % len(ps)}

    def error_log_path(self):
        return os.path.join(config.APP_DIR, "error.log")

    def log_error(self, where, detail):
        """把错误写进 error.log（带时间戳；超过 2MB 自动滚成 .1）。前端也能通过 log_ui_error 写。"""
        try:
            p = self.error_log_path()
            try:
                if os.path.exists(p) and os.path.getsize(p) > 2 * 1024 * 1024:
                    bak = p + ".1"
                    if os.path.exists(bak):
                        os.remove(bak)
                    os.rename(p, bak)
            except Exception:
                pass
            with open(p, "a", encoding="utf-8") as f:
                f.write("\n===== %s [%s] =====\n%s\n" % (
                    time.strftime("%Y-%m-%d %H:%M:%S"), where, str(detail)[:8000]))
            return {"ok": True}
        except Exception:
            return {"ok": False}

    def log_ui_error(self, msg, source="", line="", stack=""):
        """前端 JS 错误（window.onerror / unhandledrejection）转发到这里"""
        return self.log_error("ui", "%s\n  来源: %s:%s\n  堆栈: %s" % (msg, source, line, str(stack)[:3000]))

    def open_logs_dir(self):
        """打开日志所在文件夹（设置页按钮）"""
        try:
            d = config.APP_DIR
            os.makedirs(d, exist_ok=True)
            if posix_compat.IS_WINDOWS:
                os.startfile(d)                       # noqa: S606
            else:
                import subprocess
                subprocess.Popen(["xdg-open", d])
            return {"ok": True, "msg": "已打开日志文件夹：%s" % d}
        except Exception as e:
            return {"ok": False, "msg": str(e)[:150]}

    def cancel_mm_op(self):
        """中断当前的长任务（检查更新 / 查重 / 扫描）：置位后各循环在下一次迭代退出，已算出的结果会保存"""
        self._mm_cancel = True
        return {"ok": True, "msg": "已请求停止（正在收尾，已完成的进度会保留）"}

    def _updates_path(self):
        return os.path.join(config.APP_DIR, "model_updates.json")

    def _load_updates(self):
        try:
            with open(self._updates_path(), "r", encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict) and isinstance(d.get("items"), dict):
                return d
        except Exception:
            pass
        return {"checked_at": 0, "items": {}}

    def _save_updates(self, data):
        return config._save_json_atomic(self._updates_path(),data)

    def _sidecar_brief(self, path):
        """从侧车文件读出「模型名 / 版本名 / 底模 / 版本日期」（纯本地，不发网络）。

        侧车（.info.json）结构实测：{"name": 模型名, "modelId": ..., "version": {"id","name","baseModel","publishedAt"}}
        """
        out = {}
        try:
            info_path = model_manager.find_info_file(path)
        except Exception:
            info_path = None
        if not info_path:
            return out
        try:
            with open(info_path, "r", encoding="utf-8") as f:
                d = json.load(f)
        except Exception:
            return out
        if not isinstance(d, dict):
            return out
        ver = d.get("version") if isinstance(d.get("version"), dict) else {}
        out["model_name"] = str(d.get("name") or d.get("modelName") or "").strip()
        cre = d.get("creator")
        if isinstance(cre, dict):
            cre = cre.get("username") or cre.get("name") or ""
        out["author"] = str(cre or "").strip()
        out["version_name"] = str(ver.get("name") or d.get("versionName") or "").strip()
        out["base"] = str(ver.get("baseModel") or d.get("baseModel") or "").strip()
        dt = str(ver.get("publishedAt") or ver.get("createdAt") or "").strip()
        out["date"] = dt[:10] if dt else ""
        return out

    def _enrich_upd_records(self):
        """给旧缓存（缺版本名/模型名）就地补齐——只读侧车，不发网络请求。

        旧版检查结果里只有版本 ID（界面显示「当前版本：2910935」看不懂），这里补成可读的版本名。
        试过的条目标 _enr=1，避免每次打开都重复读盘。
        """
        items = self._updates.get("items") or {}
        changed = 0
        for p, it in items.items():
            if not isinstance(it, dict) or it.get("_enr"):
                continue
            sc = self._sidecar_brief(p)
            if not sc:
                it["_enr"] = 1        # 没侧车：标记过，别反复读
                changed += 1
                continue
            if not it.get("local_name") and sc.get("version_name"):
                it["local_name"] = sc["version_name"]; changed += 1
            if not it.get("model_name") and sc.get("model_name"):
                it["model_name"] = sc["model_name"]; changed += 1
            if not it.get("local_base") and sc.get("base"):
                it["local_base"] = sc["base"]; changed += 1
            if not it.get("local_date") and sc.get("date"):
                it["local_date"] = sc["date"]; changed += 1
            if not it.get("author") and sc.get("author"):
                it["author"] = sc["author"]; changed += 1
            it["_enr"] = 1
        if changed:
            self._save_updates(self._updates)
        return changed

    def _record_update_batch(self, items):
        """Bounded, independent check snapshots; never modifies model files."""
        progress = self._mm_upd_state
        batch = {"id": progress.get("batch_id") or uuid.uuid4().hex,
                 "started_at": int(progress.get("checked_at") or time.time()),
                 "finished_at": int(time.time()), "scope": progress.get("scope", "all"),
                 "total": int(progress.get("total") or 0), "done": int(progress.get("done") or 0),
                 "newer": int(progress.get("newer") or 0), "failed": int(progress.get("failed") or 0),
                 "status": "stopped" if progress.get("cancelled") else "partial" if progress.get("failed") or int(progress.get("done") or 0) < int(progress.get("total") or 0) else "complete",
                 "items": copy.deepcopy(items)}
        batches = self._updates.get("batches")
        batches = batches if isinstance(batches, list) else []
        self._updates["batches"] = [batch] + [b for b in batches if isinstance(b, dict) and b.get("id") != batch["id"]][:19]
        return batch

    # ---------------- 模型更新订阅 ----------------
    def _watch_file(self):
        return getattr(self, "_model_watch_path", "") or os.path.join(
            config.APP_DIR, "model_watch.json")

    def _watch_loop(self):
        """每 5 分钟检查一次是否有到期订阅；实际网络请求仍按每订阅间隔节流。"""
        stop = getattr(self, "_watch_stop", None)
        if stop is None:
            self._watch_stop = stop = threading.Event()
        while not stop.wait(300):
            try:
                if self.cfg.get("model_watch_enabled") is not True:
                    continue
                import model_watch
                due = model_watch.due(self._watch_file())
                if due:
                    self._watch_run([item["id"] for item in due])
            except Exception:
                continue

    def model_watch_list(self):
        """订阅列表 + 未读数 + stale；只读本地清单。"""
        try:
            import model_watch
            out = model_watch.summary(self._watch_file())
            out["enabled"] = self.cfg.get("model_watch_enabled") is True
            out["interval_hours"] = int(self.cfg.get("model_watch_interval_hours") or 24)
            out["state"] = dict(getattr(self, "_watch_state", None) or {})
            return out
        except Exception as exc:
            return {"ok": False, "msg": "订阅读取失败：%s" % str(exc)[:200],
                    "subscriptions": [], "total": 0, "unread": 0, "stale": 0}

    def model_watch_add(self, model_id="", author="", name="", path="",
                        local_version_id="", include_early_access=None,
                        interval_hours=None):
        """订阅模型或作者；path 可指向本地模型行，用于自动填 ID/版本。"""
        try:
            import model_watch
            row = None
            if path:
                target = model_integrity.norm_path(path)
                row = next((item for item in (getattr(self, "model_rows", None) or [])
                            if model_integrity.norm_path(str(item.get("path") or "")) == target),
                           None)
                if row:
                    model_id = model_id or row.get("modelId") or ""
                    author = author or row.get("author") or ""
                    name = name or row.get("name") or ""
                    local_version_id = local_version_id or row.get("verId") or ""
            local_versions = {}
            for item in getattr(self, "model_rows", None) or []:
                mid = str(item.get("modelId") or "")
                if not mid or not item.get("verId"):
                    continue
                if item.get("author") and author and str(item.get("author")).casefold() == str(author).casefold():
                    local_versions[mid] = str(item.get("verId") or "")
            if row:
                mid = str(row.get("modelId") or "")
                if mid:
                    local_versions[mid] = str(row.get("verId") or "")
            if include_early_access is None:
                include_early_access = self.cfg.get("model_watch_include_early_access") is True
            if interval_hours is None:
                interval_hours = self.cfg.get("model_watch_interval_hours") or 24
            item = model_watch.add(self._watch_file(), model_id, author, name,
                                   local_version_id, include_early_access, interval_hours,
                                   local_versions=local_versions)
            if self.cfg.get("model_watch_enabled") is True and not getattr(
                    self, "_watch_thread_started", False):
                self._watch_thread_started = True
                threading.Thread(target=self._watch_loop, daemon=True).start()
            return {"ok": True, "subscription": item}
        except ValueError as exc:
            return {"ok": False, "msg": str(exc)[:200]}
        except Exception as exc:
            return {"ok": False, "msg": "订阅失败：%s" % str(exc)[:200]}

    def model_watch_remove(self, watch_id):
        try:
            import model_watch
            removed = model_watch.remove(self._watch_file(), watch_id)
            return {"ok": bool(removed), "removed": removed,
                    "msg": "已取消订阅" if removed else "订阅不存在"}
        except Exception as exc:
            return {"ok": False, "msg": str(exc)[:200]}

    def model_watch_ignore(self, watch_id, version_id):
        try:
            import model_watch
            return model_watch.ignore_version(self._watch_file(), watch_id, version_id)
        except Exception as exc:
            return {"ok": False, "msg": str(exc)[:200]}

    def model_watch_ack(self, watch_id, version_ids=None):
        try:
            import model_watch
            return model_watch.acknowledge(self._watch_file(), watch_id, version_ids)
        except Exception as exc:
            return {"ok": False, "msg": str(exc)[:200]}

    def _watch_fetch_model(self, model_id):
        if not getattr(self, "api", None):
            return None
        return self.api.get_model(str(model_id))

    def _watch_run(self, watch_ids=None):
        """同步执行一次到期检查；调用方负责放到后台线程。绝不下载/购买。"""
        import model_watch
        wanted = {str(item) for item in (watch_ids or []) if str(item)}
        data = model_watch.load(self._watch_file())
        subs = [item for item in data["subscriptions"]
                if not wanted or item["id"] in wanted]
        checked = new = 0
        errors = []
        if not subs:
            return {"ok": False, "msg": "没有到期订阅", "checked": 0}
        for item in subs:
            try:
                if item.get("kind") == "author":
                    rows = [row for row in (getattr(self, "model_rows", None) or [])
                            if str(row.get("author") or "").casefold() ==
                            str(item.get("author") or "").casefold()
                            and row.get("modelId")]
                    seen = set()
                    models = []
                    for row in rows:
                        model_id = str(row.get("modelId"))
                        if model_id in seen:
                            continue
                        seen.add(model_id)
                        fetched = self._watch_fetch_model(model_id)
                        if isinstance(fetched, dict):
                            models.append(fetched)
                        if len(models) >= 50:
                            break
                    out = model_watch.check_author(self._watch_file(), item["id"], models)
                else:
                    fetched = self._watch_fetch_model(item.get("model_id"))
                    if not isinstance(fetched, dict):
                        raise RuntimeError("接口未返回模型")
                    out = model_watch.check_model(self._watch_file(), item["id"], fetched)
                checked += 1
                new += int(out.get("new") or 0)
            except Exception as exc:
                model_watch.check_failed(self._watch_file(), item["id"], str(exc)[:300])
                errors.append({"id": item["id"], "msg": str(exc)[:200]})
        self._watch_state = {"running": False, "checked_at": int(time.time()),
                             "msg": "已检查 %d 个订阅" % checked,
                             "new": new, "errors": errors}
        return {"ok": not errors, "checked": checked, "new": new, "errors": errors,
                "msg": self._watch_state["msg"]}

    def model_watch_check(self, watch_id="", force=False, wait=False):
        """检查订阅更新；默认后台。失败保留上次结果并标 stale。"""
        import model_watch
        if getattr(self, "_watch_state", {}).get("running"):
            return {"ok": True, "started": False, "msg": "正在检查订阅"}
        if watch_id:
            item = model_watch.get(self._watch_file(), watch_id)
            ids = [watch_id] if item else []
        else:
            ids = [item["id"] for item in model_watch.due(self._watch_file(), force=force)]
        if not ids:
            return {"ok": True, "started": False, "msg": "没有到期的订阅"}
        state = {"running": True, "checked_at": 0, "msg": "正在检查订阅…",
                 "new": 0, "errors": []}
        self._watch_state = state

        def work():
            try:
                result = self._watch_run(ids)
                state.update({"new": int(result.get("new") or 0),
                              "errors": result.get("errors") or []})
            except Exception as exc:
                state.update({"errors": [{"id": "", "msg": str(exc)[:300]}],
                              "msg": "检查失败"})
            finally:
                state["running"] = False
                state["checked_at"] = int(time.time())

        if wait:
            work()
            return {"ok": not bool(state.get("errors")), "started": True,
                    "msg": state.get("msg"), "state": dict(state)}
        threading.Thread(target=work, daemon=True).start()
        return {"ok": True, "started": True, "msg": "已开始检查订阅", "state": dict(state)}

    def get_model_updates(self):
        """缓存的更新检查结果（模型列表挂 ❗ 用）+ 上次检查时间

        旧缓存会被就地补上「版本名/模型名」（从侧车读，不联网），所以界面直接显示可读的版本名。
        """
        try:
            self._enrich_upd_records()
        except Exception:
            pass
        configured=self.cfg.get("models_dirs") or [self.cfg.get("models_dir") or self.cfg.get("download_dir") or ""]
        roots=[os.path.normcase(os.path.abspath(p)).rstrip(os.sep) for p in configured if isinstance(p,str) and p]
        batches = self._updates.get("batches")
        batches = batches if isinstance(batches, list) else []
        exists = {}
        def in_library(path):
            if not isinstance(path, str): return False
            if path not in exists:
                p=os.path.normcase(self._resolve_model_path(path))
                exists[path] = os.path.isfile(p) and (not roots or any(p.startswith(root+os.sep) for root in roots))
            return exists[path]
        return {"checked_at": int(self._updates.get("checked_at") or 0),
                "v": int(self._updates.get("v") or 1),
                "batches": [{**b, "items": {self._resolve_model_path(p): r for p, r in b.get("items", {}).items() if isinstance(r, dict) and in_library(p)}}
                            for b in batches[:20] if isinstance(b, dict) and isinstance(b.get("items"), dict)],
                "items": {self._resolve_model_path(path):record for path,record in (self._updates.get("items") or {}).items()
                          if in_library(path)}}


    def sync_local_model_updates(self):
        """Local-only synchronization. Missing roots preserve all cached records."""
        if getattr(self,"_updates_sync_running",False) or self.mm_scan_state.get("running") or self._mm_upd_state.get("running"):
            return {"ok":False,"msg":"扫描 / 更新检查正在运行，请稍后同步"}
        configured=list(self.cfg.get("models_dirs") or [])+[self.cfg.get("models_dir") or self.cfg.get("download_dir") or ""]
        configured=list(dict.fromkeys(str(p).strip() for p in configured if str(p or "").strip()))
        if not configured or any(not os.path.isdir(p) for p in configured):
            return {"ok":False,"msg":"模型目录不可用或离线，保留全部更新记录，请检查模型目录"}
        self._updates_sync_running=True
        try:
            self.scan_models()
            deadline=time.monotonic()+120
            while self.mm_scan_state.get("running") and time.monotonic()<deadline:time.sleep(.05)
            if self.mm_scan_state.get("running"):return {"ok":False,"msg":"扫描尚未完成，未清理更新记录"}
            if str(self.mm_scan_state.get("msg", "")).startswith("扫描失败") or any(not os.path.isdir(p) for p in configured):
                return {"ok":False,"msg":"扫描失败或目录已离线，保留原更新记录"}
            # OS existence is authoritative; scan-hidden records are not treated as deleted files.
            norm=lambda p:os.path.normcase(os.path.abspath(p))
            alive={norm(r["path"]):r["path"] for r in self.model_rows}
            current=self._updates.get("items") or {};kept={}
            for path,item in current.items():
                if norm(path) in alive and os.path.isfile(alive[norm(path)]):kept[alive[norm(path)]]=item
            data=dict(self._updates,items=kept)
            if not config._save_json_atomic(self._updates_path(),data):return {"ok":False,"msg":"更新记录保存失败，旧记录仍保留"}
            self._updates=data;self._mm_upd_state["items"]=kept
            return {"ok":True,"removed":len(current)-len(kept),"count":len(self.model_rows),"msg":"同步完成：本地 %d 个模型，清理 %d 个失效更新记录（未删除模型文件）"%(len(self.model_rows),len(current)-len(kept))}
        finally:self._updates_sync_running=False

    def clear_model_update_results(self):
        """Clear only cached check results and batch snapshots, never model/download files."""
        if self._mm_upd_state.get("running") or getattr(self, "_updates_sync_running", False):
            return {"ok": False, "msg": "请先停止检查或等待同步完成，再清空检查记录"}
        data = dict(self._updates, items={}, batches=[], checked_at=0)
        if not self._save_updates(data):
            return {"ok": False, "msg": "检查记录保存失败，原记录已保留"}
        self._updates = data
        self._mm_upd_state = dict(self._mm_upd_state, items={}, total=0, done=0, newer=0, running=False)
        return {"ok": True, "msg": "已清空检查列表与批次记录，未删除任何模型或下载历史"}

    def get_mm_update_state(self):
        return self._mm_upd_state

    @requires_civitai_key("dict")
    def mm_check_updates(self, force=False, paths=None):
        """检查更新（后台，不会自动下载）。

        规则：以本地版本所在底模为准 —— **同底模有更新**才算「有新版」；
        最新版换了底模（如 Anima→Krea）只记为「其它底模版本」，不算更新、不打扰。
        结果写 model_updates.json 缓存，默认 24 小时内不重复查（force=True 强制）。

        paths 非空时**只检查勾选的这几个**（显式选择 → 忽略 24h 缓存与更新白名单，立即查）。
        """
        if self._mm_upd_state.get("running") or getattr(self,"_updates_sync_running",False):
            return {"started": False, "msg": "正在检查或同步中…"}
        only = [p for p in (paths or []) if p]
        if only:
            want = set(only)
            rows = [r for r in self.model_rows if r.get("path") in want and r.get("modelId") and r.get("verId")]
            if not rows:
                return {"started": False,
                        "msg": "勾选的条目里没有可检查的（需要 C 站信息；缺的可先跑一次「🔍 反向解析」）"}
            force = True                       # 显式勾选 = 直接重查
        else:
            rows = [r for r in self.model_rows if r.get("modelId") and r.get("verId")]
            if not rows:
                return {"started": False, "msg": "没有可检查的模型（需要先扫描；缺侧车信息的可先跑反向解析）"}
        now = int(time.time())
        fresh = int(self._updates.get("checked_at") or 0)
        if (not only) and (not force) and self._updates.get("items") and (now - fresh) < 24 * 3600:
            return {"started": False, "recent": True,
                    "msg": "24 小时内已检查过（%s）；要重查请点「强制刷新」" % time.strftime("%m-%d %H:%M", time.localtime(fresh))}
        wl = self._wl()
        groups = {}
        for r in rows:
            mid = str(r.get("modelId") or "")
            if (not only) and mid in wl:
                continue                      # 更新白名单：这个模型不再提醒（勾选手动检查时除外）
            groups.setdefault(mid, []).append(r)
        if not groups:
            return {"started": False, "msg": "所有模型都在更新白名单里（可在更新页面「📋 白名单」里移除）"}
        self._mm_cancel = False
        self._mm_upd_state = {"running": True, "total": len(groups), "done": 0,
                              "msg": ("检查勾选的 %d 个…" % len(groups)) if only else "检查更新…",
                              "newer": 0, "other_base": 0, "checked_at": now, "items": {},
                              "wl_skipped": len(wl), "failed": 0, "batch_id": uuid.uuid4().hex,
                              "scope": "selected" if only else "all",
                              "paths": [r["path"] for rs in groups.values() for r in rs]}

        def work():
            api = getattr(self, "api", None)
            items, newer, other = {}, 0, 0
            self._mm_upd_state["items"] = items
            fails = 0

            def _ver_bytes(v):
                """版本主文件体积（字节）；C 站只给 sizeKB，缺了就如实留 None。"""
                try:
                    files = v.get("files") or []
                    f = next((x for x in files if x.get("primary")), files[0] if files else None) or {}
                    kb = float(f.get("sizeKB") or 0)
                    return int(kb * 1024) if kb > 0 else None
                except Exception:
                    return None
            for i, (mid, rs) in enumerate(groups.items()):
                if self._mm_cancel:                      # ★ 用户点了「停止」：保存已完成的，立刻收尾
                    try:
                        cur = self._updates.get("items") or {}
                        cur.update(items)
                        self._updates["items"] = cur
                        self._mm_upd_state["cancelled"] = True
                        self._record_update_batch(items)
                        self._save_updates(self._updates)
                    except Exception:
                        pass
                    self._mm_upd_state["cancelled"] = True
                    self._mm_upd_state["running"] = False
                    self._mm_upd_state["msg"] = "已停止（已检查 %d/%d，结果已保存）" % (i, len(groups))
                    return
                if self._mm_upd_state.get("_stop"):
                    break
                m = None
                try:
                    m = api.get_model(mid) if api else None
                except Exception:
                    fails += 1
                    self._mm_upd_state["failed"] = fails
                    if fails >= 5:
                        self._mm_upd_state["msg"] = "连续请求失败，已中止（网络或接口问题）"
                        break
                    time.sleep(0.5)
                    continue
                vs = (m or {}).get("modelVersions") or []
                if vs:
                    for r in rs:
                        lv = str(r.get("verId") or "")
                        lb = (r.get("base") or "").strip()
                        idx = -1
                        for k, v in enumerate(vs):
                            if str(v.get("id")) == lv:
                                idx = k
                                break
                        rec = {"model_id": mid, "local_version": lv, "local_base": lb,
                               "model_name": (m.get("name") or "").strip(),
                               "model_type": (m.get("type") or "").strip(),
                               "checked_at": now, "has_update": False, "other_base": False}
                        if idx < 0:
                            sc0 = self._sidecar_brief(r["path"])
                            if sc0.get("version_name"):
                                rec["local_name"] = sc0["version_name"]
                            if sc0.get("base"):
                                rec["local_base"] = sc0["base"]
                            if sc0.get("date"):
                                rec["local_date"] = sc0["date"]
                            if not rec.get("model_name") and sc0.get("model_name"):
                                rec["model_name"] = sc0["model_name"]
                            rec["unknown"] = True
                            rec["msg"] = "本地版本不在 C 站列表（无法判定；版本信息取自本地文件）"
                            rec["url"] = self._site_url(mid)
                            # 本地版本已下架时最需要「降级/换版」：把 C 站现存的全部版本都给出来（不限底模）
                            try:
                                def _vd0(v):
                                    return str(v.get("publishedAt") or v.get("createdAt") or "")
                                vl0 = [{"id": str(v.get("id")), "name": (v.get("name") or "").strip(),
                                        "date": _vd0(v)[:10], "url": self._site_url(mid, v.get("id")),
                                        "current": False, "base": (v.get("baseModel") or "").strip(),
                                        "size": _ver_bytes(v)}
                                       for v in vs[:30]]
                                vl0.sort(key=lambda x: x.get("date") or "", reverse=True)
                                rec["ver_list"] = vl0
                            except Exception:
                                pass
                            items[r["path"]] = rec
                            continue
                        if not lb:
                            lb = (vs[idx].get("baseModel") or "").strip()
                            rec["local_base"] = lb

                        def _vd(v):
                            return str(v.get("publishedAt") or v.get("createdAt") or "")

                        local_v = vs[idx]
                        local_date = _vd(local_v)
                        rec["local_name"] = (local_v.get("name") or "").strip()
                        rec["local_date"] = local_date[:10]
                        same_all = [v for v in vs if (v.get("baseModel") or "").strip() == lb]
                        if local_date:
                            # 按发布时间判断"比你新"（C 站列表顺序未必等于时间顺序，实测有反例）
                            newer_same = [v for v in same_all if _vd(v) > local_date]
                        else:
                            k = len([v for v in vs[:idx] if (v.get("baseModel") or "").strip() == lb])
                            newer_same = same_all[:k]
                        newer_same.sort(key=lambda v: _vd(v), reverse=True)
                        # 同底模可用版本清单（给「更新页面」的下拉：全部同底模版本，标出当前与推荐）
                        def _vl_entry(v, is_cur):
                            return {"id": str(v.get("id")), "name": (v.get("name") or "").strip(),
                                    "date": _vd(v)[:10], "url": self._site_url(mid, v.get("id")),
                                    "current": bool(is_cur), "base": (v.get("baseModel") or "").strip(),
                                    "size": _ver_bytes(v)}
                        try:
                            vl = []
                            for v in same_all:
                                vl.append(_vl_entry(v, str(v.get("id")) == lv))
                            vl.sort(key=lambda x: _vkey(x.get("name")), reverse=True)   # 语义化版本倒序
                            rec["ver_list"] = vl[:30]
                        except Exception:
                            rec["ver_list"] = []
                        if newer_same:
                            nv = newer_same[0]
                            rec.update({"has_update": True, "latest_version": str(nv.get("id")),
                                        "latest_name": nv.get("name") or "", "latest_base": (nv.get("baseModel") or lb),
                                        "latest_date": _vd(nv), "latest_size": _ver_bytes(nv),
                                        "behind": len(newer_same),
                                        "url": self._site_url(mid, nv.get("id")),
                                        # 所有"比你新"的同底模版本（版本名 + 日期 + 单独下载入口）
                                        "newer_list": [{"id": str(v.get("id")), "name": (v.get("name") or "").strip(),
                                                        "date": _vd(v)[:10], "url": self._site_url(mid, v.get("id")),
                                                        "size": _ver_bytes(v)}
                                                       for v in newer_same[:12]]})
                            newer += 1
                        else:
                            top = max(vs, key=_vd) if local_date else vs[0]   # 按时间取最新（C 站数组顺序未必是时间序）
                            if str(top.get("id")) != lv:
                                rec.update({"other_base": True, "latest_version": str(top.get("id")),
                                            "latest_name": top.get("name") or "",
                                            "latest_base": (top.get("baseModel") or ""),
                                            "latest_date": top.get("publishedAt") or top.get("createdAt") or "",
                                            "latest_size": _ver_bytes(top),
                                            "url": self._site_url(mid, top.get("id"))})
                                other += 1
                            else:
                                rec["url"] = self._site_url(mid, lv)   # 已是最新
                        items[r["path"]] = rec
                self._mm_upd_state["done"] = i + 1
                self._mm_upd_state["newer"] = newer
                self._mm_upd_state["other_base"] = other
                time.sleep(0.35)
            # ★ 合并而不是替换：勾选检查只查了一部分模型，绝不能把其他模型的更新记录冲掉
            #（旧实现在这里直接 self._updates = {...}，于是"只查勾选"会把整份缓存清成只有那几条）
            try:
                cur = self._updates.get("items") or {}
                cur.update(items)
                try:
                    cur = {p: v for p, v in cur.items() if os.path.exists(p)}   # 顺手剔掉文件已不存在的记录
                except Exception:
                    pass
                self._updates["items"] = cur
                if not only:
                    self._updates["checked_at"] = now      # 只有"全量检查"才更新上次全量时间
                self._record_update_batch(items)
                self._save_updates(self._updates)
            except Exception:
                pass
            self._mm_upd_state.update({"running": False, "items": items, "newer": newer, "other_base": other})
            if fails:
                self._mm_upd_state["msg"] = "检查结束：已处理 %d/%d，%d 次请求失败；已保存可用结果" % (self._mm_upd_state.get("done", 0), len(groups), fails)
            elif newer or other:
                self._mm_upd_state["msg"] = ("检查完成：%d 个模型有同底模更新%s"
                                             % (newer, ("；另有 %d 个只换了底模（不算更新）" % other) if other else ""))
            else:
                self._mm_upd_state["msg"] = "检查完成：没有发现有更新的模型 ✅"

        threading.Thread(target=work, daemon=True).start()
        return {"started": True, "total": len(groups), "batch_id": self._mm_upd_state["batch_id"], "checked_at": now, "paths": self._mm_upd_state["paths"]}

    @requires_civitai_key("dict")
    def mm_update_models(self, paths=None):
        """把「有新版」的模型加入下载队列（下载新版；默认落在旧版所在文件夹，不被全局目标搬走）。

        paths=None 表示全部有更新的；传入 paths 则只处理勾选的。进 mm_progress 供 UI 显示进度。
        """
        items = self._updates.get("items") or {}
        picked = []
        for r in self.model_rows:
            p = r.get("path") or ""
            if paths and p not in paths:
                continue
            it = items.get(p) or {}
            if it.get("has_update"):
                picked.append((p, it))
        if not picked:
            return {"ok": False, "msg": "没有可更新的模型：先点「⏫ 检查更新」，再勾选带 ❗ 的条目（或在结果窗里点「全部更新」）"}
        if self.mm_progress.get("running"):
            return {"ok": False, "msg": "有其它任务正在执行，稍后再试"}
        self.mm_progress = {"running": True, "total": len(picked), "done": 0, "msg": "开始更新…", "result": None}
        st = self.mm_progress

        def work():
            okn, fail, skipped, fails = 0, 0, 0, []
            for i, (p, it) in enumerate(picked):
                url = it.get("url") or self._site_url(it.get("model_id"), it.get("latest_version"))
                try:
                    item = self._enqueue_one(url, dest_dir=os.path.dirname(p), skip_if_exists=True)
                    if item.get("ok"):
                        okn += 1
                        self._mark_replace_old(item.get("task_id"), p)
                        self._record_update_journal(item, p, it, it.get("latest_version"),
                                                    it.get("latest_name"), url)
                    elif item.get("skipped"):
                        skipped += 1
                    else:
                        fail += 1
                        fails.append({"file": os.path.basename(p), "msg": item.get("msg") or "入队失败"})
                except Exception as e:
                    fail += 1
                    fails.append({"file": os.path.basename(p), "msg": str(e)[:120]})
                st["done"] = i + 1
                st["msg"] = "更新中 %d/%d（已入队 %d）" % (i + 1, len(picked), okn)
            st["result"] = fails
            st["running"] = False
            st["msg"] = ("更新完成：%d 个新版已加入下载队列%s%s（默认下到旧版所在文件夹，进度看「下载管理」）"
                         % (okn,
                            ("，跳过 %d 个（已在队列或已存在）" % skipped) if skipped else "",
                            ("，%d 个失败" % fail) if fail else ""))

        threading.Thread(target=work, daemon=True).start()
        return {"ok": True, "started": True, "total": len(picked),
                "msg": "开始更新 %d 个模型（下载新版到旧版所在文件夹）" % len(picked)}

    # ---------------- 更新影响 / 更新日志 / 安全回滚 ----------------
    _JOURNAL_MAX = 500

    def _update_journal_path(self):
        return os.path.join(config.APP_DIR, "update_journal.json")

    def _load_update_journal(self):
        try:
            with open(self._update_journal_path(), "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = None
        entries = (data or {}).get("entries") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            entries = []
        return {"version": 1, "entries": [e for e in entries if isinstance(e, dict)]}

    def _save_update_journal(self, data):
        try:
            return bool(config._save_json_atomic(
                self._update_journal_path(),
                {"version": 1, "entries": (data or {}).get("entries") or []}))
        except Exception:
            return False

    @staticmethod
    def _journal_task_ids(entry):
        ids = [str((entry or {}).get("task_id") or "")]
        ids += [str(x) for x in ((entry or {}).get("task_ids") or [])]
        return [x for x in dict.fromkeys(ids) if x]

    def _record_update_journal(self, item, old_path, rec, new_version, new_name="",
                               new_url="", new_base="", new_size=None):
        """更新入队时留痕；只记站点 URL，绝不写签名下载链或任何凭据。"""
        try:
            ids = []
            if isinstance(item, dict):
                ids = [str(x) for x in ([item.get("task_id")] + list(item.get("task_ids") or [])) if x]
            rec = rec or {}
            new_version = str(new_version or "").strip()
            if not old_path or not new_version:
                return
            old_abs = os.path.abspath(str(old_path))
            base = os.path.dirname(old_abs)
            new_abs = ""
            # 入队阶段文件名还未定；收尾时按任务回填。这里只保留可读的落点目录。
            entry = {
                "id": "%d-%s" % (int(time.time() * 1000), (ids[0][-8:] if ids else "x")),
                "task_id": ids[0] if ids else "",
                "task_ids": list(dict.fromkeys(ids)),
                "model_id": str(rec.get("model_id") or ""),
                "model_name": str(rec.get("model_name") or ""),
                "model_type": str(rec.get("model_type") or ""),
                "old_path": old_abs,
                "old_version": str(rec.get("local_version") or ""),
                "old_name": str(rec.get("local_name") or ""),
                "old_base": str(rec.get("local_base") or ""),
                "old_exists": os.path.exists(old_abs),
                "old_bytes": (os.path.getsize(old_abs) if os.path.isfile(old_abs) else None),
                "new_version": new_version,
                "new_name": str(new_name or rec.get("latest_name") or ""),
                "new_base": str(new_base or rec.get("latest_base") or ""),
                "new_url": str(new_url or rec.get("url") or ""),
                "new_bytes": (int(new_size) if isinstance(new_size, (int, float)) and new_size > 0
                              else (rec.get("latest_size") if isinstance(rec.get("latest_size"), int) else None)),
                "target_dir": base,
                "new_path": new_abs,
                "created_at": int(time.time()),
                "updated_at": int(time.time()),
                "status": "queued",
            }
            if not entry["new_url"].startswith(("http://", "https://")):
                entry["new_url"] = ""
            data = self._load_update_journal()
            entries = [e for e in data["entries"] if not (ids and set(self._journal_task_ids(e)) & set(ids))]
            entries.insert(0, entry)
            data["entries"] = entries[:self._JOURNAL_MAX]
            self._save_update_journal(data)
        except Exception:
            pass

    def _journal_update_status(self, task, status, note=""):
        """下载回调里回填日志状态；只按任务 id 命中，绝不猜测其它条目。"""
        try:
            tid = str(getattr(task, "id", "") or "")
            if not tid:
                return
            data = self._load_update_journal()
            changed = False
            dest = os.path.join(str(getattr(task, "dest_dir", "") or ""),
                                str(getattr(task, "filename", "") or ""))
            real_status = status
            if status == "done" and not (dest and os.path.isfile(dest)):
                real_status = "failed"
                note = "下载完成但目标文件不在原处"
            for e in data["entries"]:
                main_hit = tid in self._journal_task_ids(e)
                rb = e.get("rollback") if isinstance(e.get("rollback"), dict) else {}
                rollback_hit = str(rb.get("task_id") or "") == tid
                if not main_hit and not rollback_hit:
                    continue
                e["updated_at"] = int(time.time())
                if main_hit:
                    e["status"] = real_status
                    if note:
                        e["note"] = str(note)[:300]
                    if real_status == "done":
                        e["new_path"] = os.path.abspath(dest)
                        e["new_exists"] = True
                    e["old_exists"] = bool(e.get("old_path") and os.path.exists(e.get("old_path")))
                if rollback_hit:
                    rb["status"] = "done" if real_status == "done" else "failed"
                    rb["msg"] = ("旧版文件已恢复；新版未被删除" if real_status == "done"
                                 else ("旧版重新下载失败：%s；新版未被删除" % (note or "下载中断")))
                    e["rollback"] = rb
                    if real_status == "done":
                        e["old_exists"] = bool(e.get("old_path") and os.path.exists(e.get("old_path")))
                changed = True
            if changed:
                self._save_update_journal(data)
        except Exception:
            pass

    def _update_item_for_path(self, path):
        items = self._updates.get("items") or {}
        if path in items:
            return items.get(path) or {}
        try:
            key = os.path.normcase(os.path.abspath(path))
        except Exception:
            return {}
        for p, it in items.items():
            try:
                if os.path.normcase(os.path.abspath(p)) == key:
                    return it or {}
            except Exception:
                continue
        return {}

    def update_impact(self, paths=None, version_id=""):
        """只读更新影响：引用计数 + 底模/目录/空间检查；不下载、不改文件。"""
        try:
            raw = paths if isinstance(paths, (list, tuple)) else ([paths] if paths else [])
            wanted = [str(p).strip() for p in raw if str(p or "").strip()]
            wanted = list(dict.fromkeys(wanted))
            truncated = len(wanted) > 50
            if truncated:
                wanted = wanted[:50]
            if not wanted:
                items = self._updates.get("items") or {}
                wanted = [p for p, it in items.items() if isinstance(it, dict) and it.get("has_update")][:50]
            if not wanted:
                return json.dumps({"ok": False, "msg": "没有可分析的更新（先检查更新，或指定模型路径）"},
                                  ensure_ascii=False)
            usage, coverage, usage_error = {}, {}, ""
            try:
                report = self._model_usage_data(False, 3)
                coverage = report.get("coverage") or {}
                for row in report.get("items") or []:
                    try:
                        usage[os.path.normcase(os.path.abspath(row.get("path") or ""))] = row
                    except Exception:
                        continue
            except Exception as e:
                usage_error = "引用统计不可用：%s" % str(e)[:160]
            row_by = {}
            for r in (getattr(self, "model_rows", None) or []):
                try:
                    row_by[os.path.normcase(os.path.abspath(r.get("path") or ""))] = r
                except Exception:
                    continue
            vid_arg = str(version_id or "").strip()
            if not re.fullmatch(r"[1-9]\d{0,19}", vid_arg):
                vid_arg = ""
            out, all_warnings = [], []
            if truncated:
                all_warnings.append("一次最多分析 50 个模型，已截断")
            if usage_error:
                all_warnings.append(usage_error)
            for path in wanted:
                try:
                    key = os.path.normcase(os.path.abspath(path))
                except Exception:
                    key = path
                it = self._update_item_for_path(path)
                row = row_by.get(key) or {}
                warnings = []
                if not it:
                    warnings.append("没有这个模型的更新检查记录；影响分析只基于本地扫描")
                if it.get("unknown"):
                    warnings.append("本地版本不在 C 站版本列表里，升级可能不是同一条版本线")
                latest = str(it.get("latest_version") or "")
                ver_list = it.get("ver_list") or []
                vid = vid_arg or latest
                if vid_arg and latest and vid_arg != latest:
                    warnings.append("分析的是指定版本（不是检查更新推荐的最新版）")
                ver = next((v for v in ver_list if str(v.get("id")) == vid), None) or {}
                if not ver and vid and vid == latest:
                    ver = {"id": vid, "name": it.get("latest_name") or "",
                           "base": it.get("latest_base") or "", "size": it.get("latest_size")}
                if not vid:
                    warnings.append("没有可分析的新版版本号；先检查更新或指定版本")
                new_name = str(ver.get("name") or it.get("latest_name") or "")
                latest_fallback = (vid == latest)
                new_base = str(ver.get("base") or (it.get("latest_base") if latest_fallback else "") or "").strip()
                new_size = ver.get("size")
                if isinstance(new_size, (int, float)) and new_size > 0:
                    new_size = int(new_size)
                elif latest_fallback and isinstance(it.get("latest_size"), int):
                    new_size = it["latest_size"]
                else:
                    new_size = None
                local_base = str(it.get("local_base") or row.get("base") or "").strip()
                if local_base and new_base and local_base.casefold() != new_base.casefold():
                    warnings.append("底模会从 %s 换成 %s：依赖它的工作流/资源库条目可能需要重新验证"
                                    % (local_base, new_base))
                elif not new_base:
                    warnings.append("新版底模未知，无法判断兼容性")
                target = os.path.dirname(os.path.abspath(path))
                dir_exists = bool(target and os.path.isdir(target))
                writable = bool(dir_exists and os.access(target, os.W_OK))
                free = None
                if dir_exists:
                    try:
                        free = int(shutil.disk_usage(target).free)
                    except Exception:
                        free = None
                if not dir_exists:
                    warnings.append("目标目录不存在：%s" % target)
                elif not writable:
                    warnings.append("目标目录不可写：%s" % target)
                if new_size is None:
                    warnings.append("新版文件体积未知（重新检查更新后可显示；不影响下载）")
                elif free is not None and free < int(new_size * 1.1):
                    warnings.append("磁盘空间可能不足：剩余 %s，新版约 %s"
                                    % (self._fmt_bytes(free), self._fmt_bytes(new_size)))
                u = usage.get(key) or {}
                media_n = int(u.get("media_count") or 0)
                wf_n = int(u.get("workflow_count") or 0)
                out.append({
                    "path": os.path.abspath(path),
                    "name": os.path.basename(path),
                    "model_id": str(it.get("model_id") or row.get("modelId") or ""),
                    "model_name": str(it.get("model_name") or row.get("civitai_name") or ""),
                    "type": str(it.get("model_type") or row.get("type") or ""),
                    "base": local_base,
                    "local_version": str(it.get("local_version") or row.get("verId") or ""),
                    "local_name": str(it.get("local_name") or row.get("versionName") or ""),
                    "new_version": vid,
                    "new_name": new_name,
                    "new_base": new_base,
                    "new_url": str(ver.get("url") or it.get("url") or ""),
                    "new_bytes": new_size,
                    "target_dir": target,
                    "dir_exists": dir_exists,
                    "dir_writable": writable,
                    "free_bytes": free,
                    "usage": {"media_count": media_n, "workflow_count": wf_n,
                              "usage_count": media_n + wf_n,
                              "last_used": u.get("last_used") or 0,
                              "duplicate_group": u.get("duplicate_group") or ""},
                    "samples": {"media": (u.get("media_samples") or [])[:3],
                                "workflow": (u.get("workflow_samples") or [])[:3]},
                    "warnings": warnings,
                })
                all_warnings.extend(["%s：%s" % (os.path.basename(path), w) for w in warnings])
            summary = {
                "count": len(out),
                "referenced": sum(1 for x in out if x["usage"]["usage_count"] > 0),
                "with_warnings": sum(1 for x in out if x["warnings"]),
                "total_new_bytes": sum(x["new_bytes"] or 0 for x in out),
                "truncated": truncated,
            }
            return json.dumps({"ok": True, "items": out, "summary": summary,
                               "warnings": all_warnings, "coverage": coverage}, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "更新影响分析失败: %s" % str(e)[:200]},
                              ensure_ascii=False)

    @staticmethod
    def _fmt_bytes(n):
        try:
            n = float(n)
        except Exception:
            return "未知"
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if n < 1024 or unit == "TB":
                return ("%.1f %s" % (n, unit)) if unit != "B" else ("%d B" % n)
            n /= 1024.0
        return "未知"

    def update_journal(self, refresh=False):
        """更新日志（最近 100 条）；refresh 时按任务队列/历史回填未落定的状态。"""
        try:
            data = self._load_update_journal()
            entries = data["entries"]
            tasks = {}
            try:
                for t in (getattr(getattr(self, "dl", None), "tasks", None) or []):
                    tasks[str(getattr(t, "id", ""))] = t
            except Exception:
                pass
            history = {}
            try:
                history = getattr(getattr(self, "dl", None), "history", None) or {}
            except Exception:
                history = {}
            def task_state(tid):
                t = tasks.get(str(tid or ""))
                if t is not None:
                    return (str(getattr(t, "status", "") or ""),
                            os.path.join(str(getattr(t, "dest_dir", "") or ""),
                                         str(getattr(t, "filename", "") or "")),
                            str(getattr(t, "error", "") or ""))
                row = history.get(str(tid or ""))
                if isinstance(row, dict):
                    return (str(row.get("status") or ""),
                            os.path.join(str(row.get("dest_dir") or ""), str(row.get("filename") or "")),
                            str(row.get("error") or ""))
                return "", "", ""

            changed = False
            rows = []
            for e in entries:
                cur = dict(e)
                old_path = str(cur.get("old_path") or "")
                new_path = str(cur.get("new_path") or "")
                cur["old_exists"] = bool(old_path and os.path.exists(old_path))
                cur["new_exists"] = bool(new_path and os.path.exists(new_path))
                if refresh and cur.get("status") == "queued":
                    st, dest, err = "", "", ""
                    for tid in self._journal_task_ids(cur):
                        st, dest, err = task_state(tid)
                        if st:
                            break
                    if st == downloader.ST_DONE:
                        if dest and os.path.isfile(dest):
                            cur["status"] = "done"
                            cur["new_path"] = os.path.abspath(dest)
                            cur["new_exists"] = True
                            changed = True
                    elif st in (downloader.ST_ERROR, downloader.ST_CANCELED):
                        cur["status"] = "failed"
                        cur["note"] = (err or ("已取消" if st == downloader.ST_CANCELED else "下载失败"))[:300]
                        changed = True
                rb = cur.get("rollback") if isinstance(cur.get("rollback"), dict) else {}
                if refresh and rb.get("status") == "redownload_queued":
                    st, dest, err = task_state(rb.get("task_id"))
                    if st == downloader.ST_DONE and dest and os.path.isfile(dest):
                        rb["status"] = "done"
                        rb["msg"] = "旧版文件已恢复；新版未被删除"
                        cur["old_exists"] = True
                        changed = True
                    elif st in (downloader.ST_ERROR, downloader.ST_CANCELED):
                        rb["status"] = "failed"
                        rb["msg"] = "旧版重新下载失败：%s；新版未被删除" % (
                            err or ("已取消" if st == downloader.ST_CANCELED else "下载中断"))
                        changed = True
                    if rb:
                        cur["rollback"] = rb
                if cur != e:
                    changed = True
                rows.append(cur)
            if changed:
                data["entries"] = rows
                self._save_update_journal(data)
            rows.sort(key=lambda x: int(x.get("created_at") or 0), reverse=True)
            return json.dumps({"ok": True, "count": len(rows), "items": rows[:100]},
                              ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "更新日志读取失败: %s" % str(e)[:200]},
                              ensure_ascii=False)

    def rollback_update(self, entry_id, confirm=False):
        """安全回滚：旧版还在 → 只回收新版；旧版不在 → 只重新下载旧版，不动新版。"""
        try:
            eid = str(entry_id or "").strip()
            if not eid:
                return json.dumps({"ok": False, "msg": "缺少更新记录 ID"}, ensure_ascii=False)
            data = self._load_update_journal()
            entry = next((e for e in data["entries"] if str(e.get("id") or "") == eid), None)
            if entry is None:
                return json.dumps({"ok": False, "msg": "更新记录不存在"}, ensure_ascii=False)
            old_path = str(entry.get("old_path") or "")
            new_path = str(entry.get("new_path") or "")
            old_exists = bool(old_path and os.path.exists(old_path))
            new_exists = bool(new_path and os.path.isfile(new_path))
            if old_exists and new_exists:
                plan = "trash_new"
            elif old_exists:
                plan = "already"
            else:
                plan = "redownload_old"
            entry["old_exists"] = old_exists
            entry["new_exists"] = new_exists
            confirmed = (confirm is True
                         or (isinstance(confirm, str) and confirm.strip().lower() in ("true", "1", "yes"))
                         or (isinstance(confirm, int) and not isinstance(confirm, bool) and confirm == 1))
            if not confirmed:
                hint = {
                    "trash_new": "确认后把新版主文件与附属文件移入回收站，旧版保持原位",
                    "already": "旧版还在、新版已不在原处，无需回滚",
                    "redownload_old": "旧版不在；确认后只重新下载旧版，新版不会被删除",
                }[plan]
                return json.dumps({"ok": True, "need_confirm": True, "plan": plan,
                                   "entry": entry, "msg": hint}, ensure_ascii=False)
            if plan == "already":
                entry["rollback"] = {"at": int(time.time()), "status": "done", "mode": "none",
                                     "msg": "旧版仍在，新版不在原处；没有执行任何删除"}
                self._save_update_journal(data)
                return json.dumps({"ok": True, "mode": "none", "entry": entry,
                                   "msg": entry["rollback"]["msg"]}, ensure_ascii=False)
            if plan == "trash_new":
                if os.path.normcase(os.path.abspath(old_path)) == os.path.normcase(os.path.abspath(new_path)):
                    return json.dumps({"ok": False, "msg": "新旧路径相同，拒绝回收"},
                                      ensure_ascii=False)
                res = self.rm_file(new_path)
                if not isinstance(res, dict) or not res.get("ok"):
                    msg = (res or {}).get("msg") if isinstance(res, dict) else "回滚失败"
                    return json.dumps({"ok": False, "msg": msg or "回滚失败",
                                       "entry": entry}, ensure_ascii=False)
                # 示例图不在 rm_file 的已知侧车清单里；只回收，失败就留痕不中断。
                # 摊平后有两种形状要收：窝里的 `<主干>_image_NN.*` 与老的 `<主干>.images/`。
                # 少收一种，回滚完盘上还留着新版的示例图，而权重已经退回旧版了。
                images_note = ""
                doomed = []
                legacy_dir = os.path.splitext(new_path)[0] + example_media.LEGACY_DIR_SUFFIX
                if os.path.isdir(legacy_dir):
                    doomed.append(legacy_dir)
                doomed += [fp for fp, _k, _i in example_media.collect(new_path, include_legacy=False)]
                for images_dir in doomed:
                    try:
                        if posix_compat.IS_WINDOWS:
                            ok_img = _recycle_to_trash([images_dir])
                        else:
                            ok_img = posix_compat.trash([images_dir])
                        if not ok_img:
                            images_note = "；示例图未能移入回收站，已保留"
                    except Exception:
                        images_note = "；示例图回收失败，已保留"
                entry["rollback"] = {"at": int(time.time()), "status": "done", "mode": "trash_new",
                                     "path": os.path.abspath(new_path),
                                     "msg": "新版已移入回收站，旧版未改动" + images_note}
                entry["new_exists"] = False
                entry["updated_at"] = int(time.time())
                self._save_update_journal(data)
                try:
                    self.scan_models()
                except Exception:
                    pass
                return json.dumps({"ok": True, "mode": "trash_new", "entry": entry,
                                   "msg": entry["rollback"]["msg"]}, ensure_ascii=False)
            # 旧版不在：只恢复旧版，绝不删除新版
            mid = str(entry.get("model_id") or "")
            oldv = str(entry.get("old_version") or "")
            if not (mid and oldv):
                return json.dumps({"ok": False, "msg": "日志缺少旧版模型/版本号，无法重新下载；新版未改动"},
                                  ensure_ascii=False)
            target = os.path.dirname(old_path) if old_path else str(entry.get("target_dir") or "")
            item = self._enqueue_one(self._site_url(mid, oldv), dest_dir=target, skip_if_exists=True)
            if not item.get("ok"):
                if item.get("skipped"):
                    entry["rollback"] = {"at": int(time.time()), "status": "skipped",
                                         "mode": "redownload_old",
                                         "msg": "旧版文件已存在或已在校验队列，未重复下载；新版未改动"}
                    self._save_update_journal(data)
                    return json.dumps({"ok": True, "mode": "redownload_old", "skipped": True,
                                       "entry": entry, "msg": entry["rollback"]["msg"]},
                                      ensure_ascii=False)
                return json.dumps({"ok": False, "msg": item.get("msg") or "旧版重新下载入队失败",
                                   "entry": entry}, ensure_ascii=False)
            tid = item.get("task_id") or next(iter(item.get("task_ids") or []), "")
            entry["rollback"] = {"at": int(time.time()), "status": "redownload_queued",
                                 "mode": "redownload_old", "task_id": str(tid or ""),
                                 "msg": "旧版已加入下载队列；新版文件保持不动，下载完成后再由你决定"}
            entry["updated_at"] = int(time.time())
            self._save_update_journal(data)
            return json.dumps({"ok": True, "mode": "redownload_old", "entry": entry,
                               "msg": entry["rollback"]["msg"]}, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "回滚失败: %s" % str(e)[:200]},
                              ensure_ascii=False)

    def _site_base(self):
        """站点根（带 scheme、无尾斜杠）：设置里的 site_domain，缺省 civitai.red。

        链接与 API 必须用同一个根：设了镜像站却把「打开模型页/图片页」写成 civitai.com，
        用户点过去只会得到污染解析或超时。
        """
        d = str(self.cfg.get("site_domain") or "civitai.red").strip().strip("/")
        return d if "://" in d else "https://" + d

    def _site_url(self, model_id, version_id=None):
        u = "%s/models/%s" % (self._site_base(), model_id)
        if version_id:
            u += "?modelVersionId=%s" % version_id
        return u

    def mm_rename_preview(self, act="rename_c", paths=None):
        """批量改名「只读试算」：算出新旧文件名给用户预览，绝不修改任何文件。
        act: rename_c（文件名→C站名） / localize（文件名→中文，需要翻译时走百度翻译，不落盘）"""
        rows = self._selected_model_rows(paths)
        if not rows:return {"started":False,"msg":"当前选择没有可处理的模型，请刷新列表重新选择"}
        out = []
        appid = self.cfg.get("baidu_appid", "").strip()
        key = self.cfg.get("baidu_key", "").strip()
        for r in rows:
            old = os.path.basename(r["path"])
            try:
                info = dict(r.get("info") or {})
                if act == "localize":
                    nm = (info.get("name") or "").strip()
                    if nm and not translator._is_cjk(nm):
                        info["name"] = translator.translate(nm, appid, key, cfg=self.cfg) or nm
                newp, msgs = model_manager.rename_to_civitai(
                    r["path"], info, dry_run=True, clean_rules=self.cfg.get("rename_clean_rules") or "", include_version=self.cfg.get("filename_include_version",False))
                out.append({"path": r["path"], "old": old,
                            "new": os.path.basename(newp) if newp else "",
                            "same": os.path.normpath(newp or "") == os.path.normpath(r["path"]),
                            "msg": "; ".join(msgs or [])[:140]})
            except Exception as e:
                out.append({"path": r["path"], "old": old, "new": "", "same": False, "msg": str(e)[:140]})
        return {"ok": True, "items": out}

    def mm_rename(self, paths=None):
        """重命名为 C 站模型名（后台线程）；按设置里的清理规则去掉逗号/括号等符号"""
        if getattr(self,"mm_progress",{}).get("running"):return {"started":False,"msg":"已有模型操作正在进行"}
        if paths is not None:
            selected={os.path.normcase(self._resolve_model_path(p)) for p in paths if isinstance(p,str)}
            rows=[r for r in self.model_rows if os.path.normcase(self._resolve_model_path(r["path"])) in selected]
        else:rows=list(self.model_rows)
        if not rows:
            return {"started": False, "msg": "没有可重命名的模型"}
        self.mm_progress = {"running": True, "total": len(rows), "done": 0, "msg": "", "result": []}
        _clean = self.cfg.get("rename_clean_rules") or ""

        def work():
            for r in rows:
                try:
                    renamed, msgs = model_manager.rename_to_civitai(
                        r["path"], r.get("info") or {}, clean_rules=_clean, include_version=self.cfg.get("filename_include_version",False))
                    if renamed != r["path"]:
                        self._relocate_model(r["path"], renamed)
                        self._ops_record("rename", "批量重命名 %s" % os.path.basename(r["path"]),
                                         [{"old": r["path"], "new": renamed}], True)
                    self.mm_progress["result"].append({"path": r["path"], "msgs": msgs})
                except Exception as e:
                    self.mm_progress["result"].append({"path": r["path"], "msgs": [str(e)]})
                self.mm_progress["done"] += 1
            self.mm_progress["running"] = False
            self.mm_progress["msg"] = "重命名完成"

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    def mm_localize(self, paths=None):
        """汉化文件名（后台线程）"""
        appid = self.cfg.get("baidu_appid", "").strip()
        key = self.cfg.get("baidu_key", "").strip()
        if getattr(self,"mm_progress",{}).get("running"):return {"started":False,"msg":"已有模型操作正在进行"}
        if paths is not None:
            selected={os.path.normcase(self._resolve_model_path(p)) for p in paths if isinstance(p,str)}
            rows=[r for r in self.model_rows if os.path.normcase(self._resolve_model_path(r["path"])) in selected]
        else:rows=list(self.model_rows)
        if not rows:return {"started":False,"msg":"没有可重命名的模型"}
        self.mm_progress = {"running": True, "total": len(rows), "done": 0, "msg": "", "result": []}

        def work():
            for r in rows:
                info = r.get("info") or {}
                name = (info.get("name") or "").strip()
                try:
                    zh = name
                    if name and not translator._is_cjk(name):
                        zh = translator.translate(name, appid, key, cfg=self.cfg) or name
                    if zh and zh != name:
                        meta2 = dict(info)
                        meta2["name"] = zh
                        renamed, _ = model_manager.rename_to_civitai(
                            r["path"], meta2, clean_rules=self.cfg.get("rename_clean_rules") or "", include_version=self.cfg.get("filename_include_version",False))
                        if renamed != r["path"]: self._relocate_model(r["path"], renamed)
                        # 即使因「目标已存在」没改名，也把中文名与英文原名记进对照侧车，
                        # 这样工作流里的英文引用在插件与工作流分析里仍能对上本地文件。
                        import name_alias
                        name_alias.record_translation(renamed if os.path.isfile(renamed) else r["path"], name, zh)
                        self.mm_progress["result"].append({"path": r["path"], "ok": True})
                except Exception:
                    pass
                self.mm_progress["done"] += 1
            self.mm_progress["running"] = False
            self.mm_progress["msg"] = "汉化完成"

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    def mm_gen_json(self, paths=None, overwrite=False):
        """生成 SD json（后台线程）"""
        rows = self._selected_model_rows(paths)
        if not rows:return {"started":False,"msg":"当前选择没有可处理的模型，请刷新列表重新选择"}
        self.mm_progress = {"running": True, "total": len(rows), "done": 0, "msg": "", "result": []}

        def work():
            ok = skip = 0
            for r in rows:
                try:
                    info_path = model_manager.find_info_file(r["path"])
                    if not info_path:
                        continue
                    with open(info_path, "r", encoding="utf-8") as f:
                        info = json.load(f)
                    sd = reverse_parse.info_to_sd_metadata(info)
                    if sd:
                        b, _ = os.path.splitext(r["path"])
                        dst = b + ".json"
                        if os.path.exists(dst) and not overwrite:
                            skip += 1
                        else:
                            with open(dst, "w", encoding="utf-8") as f:
                                json.dump(sd, f, ensure_ascii=False, indent=2)
                            ok += 1
                except Exception:
                    pass
                self.mm_progress["done"] += 1
            self.mm_progress["running"] = False
            self.mm_progress["result"] = {"ok": ok, "skip": skip}
            self.mm_progress["msg"] = "SD json 生成完成"

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    def mm_download_covers(self, paths=None):
        rows = self._selected_model_rows(paths)
        if not rows:return {"started":False,"msg":"当前选择没有可处理的模型，请刷新列表重新选择"}
        self.mm_progress = {"running": True, "total": len(rows), "done": 0, "msg": "", "result": 0}

        def work():
            api = self._new_api()
            ok = 0
            for r in rows:
                try:
                    local={};imgs=[]
                    try:
                        source=model_manager.find_info_file(r['path'])
                        if source:
                            with open(source,encoding='utf-8') as f:local=json.load(f)
                            if not isinstance(local,dict):local={}
                    except (OSError,ValueError):pass
                    # 先吃本地信息/历史缓存；确实缺图时才请求 C站，保留本地代理与三次重试兜底。
                    saved=self._ensure_download_preview(r['path'],local,allow_network=False)
                    imgs=local.get('images') or []
                    if not imgs:
                        try:
                            if r.get('verId'):imgs=api.get_model_version(r['verId']).get('images') or []
                            elif r.get('modelId'):
                                versions=api.get_model(r['modelId']).get('modelVersions') or []
                                if versions:imgs=api.get_model_version(versions[0]['id']).get('images') or []
                        except Exception:imgs=[]
                    if not saved:
                        saved=self._ensure_download_preview(r['path'],{'images':imgs})
                    if not saved:
                        b,_=os.path.splitext(r['path']);target=b+'.preview.png';cover_url=_pick_cover_url(imgs)
                        if cover_url and _fill_root_writable(os.path.dirname(os.path.abspath(r['path']))) \
                                and not _is_reparse_path(target) and not os.path.islink(target):
                            for _ in range(3):
                                if _download_image(cover_url,target,
                                                   proxy=self.cfg.get('proxy_address') if self.cfg.get('proxy_enabled') else None,
                                                   verify=self.cfg.get('ssl_verify',True),cfg=self.cfg):
                                    saved=target
                                    _cover_index_forget(r['path']);_cover_memory_forget(self,r['path'])
                                    break
                    if saved:ok+=1
                    # 视频项 mp4 一并落盘（跳过已存在；与「下载封面」同批，进度不细分）
                    if imgs:
                        try:
                            _ensure_local_videos(os.path.splitext(r['path'])[0],imgs,
                                                 proxy=self.cfg.get('proxy_address') if self.cfg.get('proxy_enabled') else None,
                                                 verify=self.cfg.get('ssl_verify',True),
                                                 limit=_video_limit_per_model(self.cfg),
                                                 max_bytes=_video_cap_bytes(self.cfg))
                        except Exception:
                            pass
                except Exception:
                    pass
                self.mm_progress["done"] += 1
            self.mm_progress["running"] = False
            self.mm_progress["result"] = ok
            self.mm_progress["msg"] = "封面下载完成"

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    def mm_translate_descs(self, paths=None):
        """把模型简介翻译成中文，写回详情页实际读取的元数据文件（find_info_file 同源）
        与 .json（保留英文原文，新增 description_zh 字段）。
        只翻译简介，不翻译触发词——触发词需保持英文原文用于提示词。"""
        appid = self.cfg.get("baidu_appid", "").strip()
        key = self.cfg.get("baidu_key", "").strip()
        rows = self._selected_model_rows(paths)
        if not rows:return {"started":False,"msg":"当前选择没有可处理的模型，请刷新列表重新选择"}
        self.mm_progress = {"running": True, "total": len(rows), "done": 0, "msg": "", "result": 0}

        def work():
            ok = 0
            no_desc = 0
            already = 0
            for r in rows:
                b, _ = os.path.splitext(r["path"])
                try:
                    info_path = model_manager.find_info_file(r["path"])
                    json_path = b + ".json"
                    info = {}
                    sd = {}
                    if info_path:
                        with open(info_path, "r", encoding="utf-8") as f:
                            info = json.load(f)
                    if os.path.exists(json_path):
                        with open(json_path, "r", encoding="utf-8") as f:
                            sd = json.load(f)
                    changed = False
                    desc = (info.get("description") or sd.get("description") or "").strip()
                    zh_in_info = info.get("description_zh")
                    zh_in_sd = sd.get("description_zh")
                    if not desc:
                        no_desc += 1
                    elif zh_in_info:
                        already += 1
                    elif zh_in_sd:
                        # 详情页同源文件缺中文但 .json 已有（旧版翻译只写了 .json）→ 同步过来
                        info["description_zh"] = zh_in_sd
                        changed = True
                    elif not translator._is_cjk(desc):
                        zh = translator.translate(desc, appid, key, cfg=self.cfg)
                        if zh and zh != desc:
                            info["description_zh"] = zh
                            sd["description_zh"] = zh
                            changed = True
                    else:
                        already += 1
                    if changed:
                        if info_path:
                            with open(info_path, "w", encoding="utf-8") as f:
                                json.dump(info, f, ensure_ascii=False, indent=2)
                        if os.path.exists(json_path):
                            with open(json_path, "w", encoding="utf-8") as f:
                                json.dump(sd, f, ensure_ascii=False, indent=2)
                        ok += 1
                except Exception:
                    pass
                self.mm_progress["done"] += 1
            self.mm_progress["running"] = False
            self.mm_progress["result"] = ok
            if ok:
                msg = "简介已翻译成中文（触发词保持英文原文，不参与翻译）"
            elif no_desc == len(rows):
                msg = "该模型暂无简介可翻译（触发词保持英文原文，不参与翻译）"
            elif already == len(rows):
                msg = "简介已经是中文（已翻译过）"
            else:
                msg = "没有可翻译的内容（或翻译服务不可用，请检查设置 → 百度翻译配置）"
            self.mm_progress["msg"] = msg

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    def mm_translate_names(self, paths=None):
        """生成中文显示名：只写模型旁 `<主干>.cft.json`，不改文件名、不动侧车原文。

        与「文件名翻译为中文」的区别：文件仍是英文名，ComfyUI / SD 的引用不受影响；
        插件和工作流分析把 `name_zh` 当显示名，英文原名继续作为身份。"""
        rows = self._selected_model_rows(paths)
        if not rows:
            return {"started": False, "msg": "当前选择没有可处理的模型，请刷新列表重新选择"}
        if getattr(self, "mm_progress", {}).get("running"):
            return {"started": False, "msg": "已有模型操作正在进行"}
        self.mm_progress = {"running": True, "total": len(rows), "done": 0, "msg": "", "result": 0}
        appid = self.cfg.get("baidu_appid", "").strip()
        key = self.cfg.get("baidu_key", "").strip()

        def work():
            import name_alias
            done = skipped = failed = 0
            cache = {}
            for r in rows:
                try:
                    info = r.get("info") or {}
                    name = str(info.get("name") or r.get("civitai_name") or "").strip()
                    if not name or translator._is_cjk(name):
                        skipped += 1
                    else:
                        if name not in cache:
                            cache[name] = translator.translate(name, appid, key, cfg=self.cfg) or ""
                        zh = cache[name]
                        if zh and zh != name:
                            name_alias.record_translation(r["path"], name, zh)
                            done += 1
                        else:
                            failed += 1
                except Exception:
                    failed += 1
                self.mm_progress["done"] += 1
            self.mm_progress["running"] = False
            self.mm_progress["result"] = done
            if done:
                msg = "已生成 %d 个中文显示名（不改文件名；工作流里的引用仍是英文名）" % done
            elif skipped == len(rows):
                msg = "这些模型已经是中文名，或没有可翻译的名称"
            else:
                msg = "没有生成中文显示名（检查设置 → 翻译服务是否可用）"
            self.mm_progress["msg"] = msg

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    def translate_texts(self, texts=None):
        """批量把文本翻译成简体中文（插件/选择器只读通道）：返回与输入同长的译文。

        只做显示用翻译：不改模型名、触发词、工作流引用值，也不写任何文件。
        翻译失败必须显式返回 ok=false，绝不能把原文冒充译文；调用方据此提示用户。
        上限 20 条 / 单条 4000 字，避免把整篇简介塞进一次调用。
        """
        if (not isinstance(texts, list) or not 1 <= len(texts) <= TRANSLATE_TEXTS_MAX_ITEMS
                or any(not isinstance(value, str) or len(value) > TRANSLATE_TEXTS_MAX_CHARS for value in texts)):
            return json.dumps({"ok": False, "desktop": True, "msg": "translation.invalid_input"}, ensure_ascii=False)
        items = list(texts)
        out, failed_indexes = [], []
        deadline = time.monotonic() + TRANSLATE_TEXTS_BUDGET_SECONDS
        for index, text in enumerate(items):
            if not text.strip() or translator._is_cjk(text):
                out.append(text)
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0.5:
                failed_indexes.append(index)
                out.append(text)
                continue
            try:
                kwargs = {"cfg": self.cfg, "strict": True}
                if remaining < 30:
                    kwargs["timeout"] = max(1.0, remaining)
                translated = translator.translate(text, **kwargs)
                if not translated:
                    raise RuntimeError("translation.empty")
                out.append(translated)
            except Exception:
                failed_indexes.append(index)
                out.append(text)
        payload = {"ok": not failed_indexes, "items": out}
        if failed_indexes:
            partial = len(failed_indexes) < len(items)
            payload.update({"desktop": True,
                            "msg": "translation.partial" if partial else "translation.failed",
                            "failed": len(failed_indexes),
                            "failed_indexes": failed_indexes})
        return json.dumps(payload, ensure_ascii=False)

    def mm_open_site(self, path):
        r = next((x for x in self.model_rows if x["path"] == path), None)
        if not r:
            return False
        url = r.get("url") or ""
        if url:
            if posix_compat.IS_WINDOWS:
                os.startfile(url)
            else:
                posix_compat.open_url(url)
            return True
        return False

    @requires_civitai_key("dict")
    def mm_check_update(self, paths=None):
        rows = self._selected_model_rows(paths)
        if not rows:return {"started":False,"msg":"当前选择没有可处理的模型，请刷新列表重新选择"}
        rows = [r for r in rows if r.get("modelId")]
        self.mm_progress = {"running": True, "total": len(rows), "done": 0, "msg": "", "result": None}

        def work():
            api = self._new_api()
            for r in rows:
                try:
                    m = api.get_model(r["modelId"])
                    vs = m.get("modelVersions") or []
                    latest = vs[0] if vs else None
                    if latest:
                        if r.get("verId") and str(r["verId"]) != str(latest["id"]):
                            r["update"] = "有新版本"
                        else:
                            r["update"] = "已是最新"
                    else:
                        r["update"] = "未知"
                except Exception:
                    r["update"] = "查询失败"
                self.mm_progress["done"] += 1
            self.mm_progress["running"] = False
            self.mm_progress["msg"] = "更新检查完成"

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    def mm_move(self, path, dest_dir):
        """把模型文件（连同 info/预览图/示例图/.images 目录等附属文件）移动到目标文件夹。
        仅允许目标位于模型管理目录内；同名冲突拒绝。"""
        try:
            if isinstance(dest_dir, (list, tuple)):
                dest_dir = dest_dir[0] if dest_dir else ""
            if not path or not os.path.exists(path):
                return {"ok": False, "msg": "模型文件不存在"}
            if not dest_dir or not os.path.isdir(dest_dir):
                return {"ok": False, "msg": "目标文件夹不存在"}
            dest_abs = os.path.abspath(dest_dir)
            roots = [os.path.abspath(r) for r in self._models_roots()]
            _ok_root = any(dest_abs.lower() == r.lower() or dest_abs.lower().startswith(r.lower() + os.sep) for r in roots)
            if not _ok_root:
                return {"ok": False, "msg": "目标不在模型管理目录内，已拒绝（可先在设置里添加该目录）"}
            src = os.path.abspath(path)
            if os.path.dirname(src) == dest_abs:
                return {"ok": False, "msg": "文件已经在该文件夹里，无需移动"}
            dst = os.path.join(dest_abs, os.path.basename(src))
            if os.path.exists(dst):
                return {"ok": False, "msg": "目标文件夹已有同名文件，已放弃（请先重命名或处理冲突）"}
            shutil.move(src, dst)
            self._relocate_model(src, dst)
            base_src, _ = os.path.splitext(src)
            base_dst, _ = os.path.splitext(dst)
            side_n = 0
            for ext in model_manager._SIDE_EXTS:
                side = base_src + ext
                if os.path.exists(side):
                    try:
                        shutil.move(side, base_dst + ext)
                        side_n += 1
                    except Exception:
                        pass
            imgs = base_src + example_media.LEGACY_DIR_SUFFIX
            if os.path.isdir(imgs):
                try:
                    shutil.move(imgs, base_dst + example_media.LEGACY_DIR_SUFFIX)
                    side_n += 1
                except Exception:
                    pass
            # 摊平后的帧与权重同窝、名字带主干前缀，上面那串拼不出它们：不一起搬就是
            # 「模型走了、示例图留在原地」，而且旧前缀的名字在新窝里无法归属。
            for fp, kind, idx in example_media.collect(src, include_legacy=False):
                ext = os.path.splitext(fp)[1]
                new_fp = (os.path.join(dest_abs, example_media.frame_name(
                              os.path.basename(base_dst), kind, idx + 1, ext))
                          if idx >= 0 else
                          os.path.join(dest_abs, os.path.basename(fp).replace(
                              os.path.basename(base_src), os.path.basename(base_dst), 1)))
                try:
                    if not os.path.lexists(new_fp):
                        shutil.move(fp, new_fp)
                        side_n += 1
                except Exception:
                    pass
            return {"ok": True, "msg": "已移动到 " + dest_abs + ("（附属文件 %d 个）" % side_n if side_n else ""),
                    "path": dst, "side": side_n}
        except Exception as e:
            return {"ok": False, "msg": "移动失败: %s" % str(e)[:140]}

    def mm_organize(self, paths=None):
        rows = self._selected_model_rows(paths)
        if not rows:return {"started":False,"msg":"当前选择没有可处理的模型，请刷新列表重新选择"}
        rules = self.cfg.get("organize_rules") or None
        env = self.cfg.get("target_env") or ""
        mode = self.cfg.get("organize_mode") or "manual"
        if not env:
            return {"started": False, "msg": "请先在 设置 → 📂 分类规则 选择 🎯 目标环境"}
        self.mm_progress = {"running": True, "total": len(rows), "done": 0, "msg": "", "result": []}

        def work():
            for r in rows:
                try:
                    root = self._root_of(r["path"])
                    new_path, msgs = model_manager.organize_model(
                        r["path"], root, dry_run=False, rules=rules, env=env, mode=mode)
                    if new_path != r["path"]:
                        self._relocate_model(r["path"], new_path)
                    self.mm_progress["result"].append(msgs)
                except Exception as e:
                    self.mm_progress["result"].append([str(e)])
                self.mm_progress["done"] += 1
            self.mm_progress["running"] = False
            self.mm_progress["msg"] = "整理完成"

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    def save_model_info(self, path, fields=None):
        """编辑模型信息并写回 .civitai.info / .json（SD 格式同步）。
        fields: {name, trained_words, description, type, base_model, version}（均为可选）"""
        import model_manager as mm
        if not path:
            return {"ok": False, "msg": "缺少模型路径"}
        info_path = mm.find_info_file(path)
        if not info_path:
            return {"ok": False, "msg": "未找到该模型的 info 文件（可先在反向解析/下载生成）"}
        fields = fields or {}
        try:
            with open(info_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
        except Exception:
            meta = {}
        changed = []
        if "name" in fields and fields["name"] is not None:
            meta["name"] = str(fields["name"]).strip()
            changed.append("模型名")
        if "trained_words" in fields and fields["trained_words"] is not None:
            raw = fields["trained_words"]
            if isinstance(raw, list):
                # 多套触发词：数组直接存（每套含逗号，不能被拆开）
                tw = [str(t).strip() for t in raw if str(t).strip()]
            else:
                tw = [t.strip() for t in str(raw).split(",") if t.strip()]
            meta["trainedWords"] = tw
            meta["trained_words"] = tw
            changed.append("触发词")
        if "description" in fields and fields["description"] is not None:
            meta["description"] = str(fields["description"])
            changed.append("简介")
        if "type" in fields and fields["type"] is not None:
            meta["type"] = str(fields["type"]).strip()
            changed.append("类型")
        if "base_model" in fields and fields["base_model"] is not None:
            meta["baseModel"] = str(fields["base_model"]).strip()
            meta["base_model"] = str(fields["base_model"]).strip()
            changed.append("基础模型")
        if "version" in fields and fields["version"] is not None:
            meta["version"] = str(fields["version"]).strip()
            changed.append("版本")
        with open(info_path, "w", encoding="utf-8", newline="") as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
        # 同步 SD 格式 json（若存在）
        base, _ = os.path.splitext(path)
        sd_path = base + ".json"
        if os.path.exists(sd_path):
            try:
                with open(sd_path, "r", encoding="utf-8") as f:
                    sd = json.load(f)
            except Exception:
                sd = {}
            if "name" in meta:
                sd["name"] = meta["name"]
            if "trainedWords" in meta:
                sd["trainedWords"] = meta["trainedWords"]
                sd["trigger_words"] = meta["trainedWords"]
            if "description" in meta:
                sd["description"] = meta["description"]
            if "baseModel" in meta:
                sd["base_model"] = meta["baseModel"]
            with open(sd_path, "w", encoding="utf-8", newline="") as f:
                json.dump(sd, f, ensure_ascii=False, indent=2)
        return {"ok": True, "msg": "已更新: " + "、".join(changed) if changed else "无修改"}

    # ---------------- 自定义封面 ----------------
    def set_custom_cover(self, path, b64):
        """上传本地图片覆盖为模型封面；覆盖已有 WebUI 预览，没有预览时写 <模型>.png。"""
        import base64
        if not path or not b64:
            return {"ok": False, "msg": "缺少参数"}
        try:
            raw = base64.b64decode(str(b64))
        except Exception:
            return {"ok": False, "msg": "图片数据无效"}
        if len(raw) > 20 * 1048576:
            return {"ok": False, "msg": "图片过大（>20MB）"}
        if not os.path.isfile(path):
            return {"ok": False, "msg": "模型文件不存在"}
        if not _fill_root_writable(os.path.dirname(os.path.abspath(path))):
            return {"ok": False, "msg": "模型目录是符号链接/junction 或不可写，已拒绝"}
        try:
            from PIL import Image, ImageOps
            import io as _io
            with Image.open(_io.BytesIO(raw)) as source:
                im = ImageOps.exif_transpose(source).convert("RGB")
                im.thumbnail((1024, 1024), Image.LANCZOS)
                written = _write_cover_everywhere(path, im)
                im.close()
        except Exception as e:
            return {"ok": False, "msg": "图片处理失败: %s" % e}
        _cover_index_forget(path)
        _cover_memory_forget(self, path)
        if not written:
            return {"ok": False, "msg": "封面目标位置是符号链接/junction 或目录不可写，已拒绝"}
        names = "、".join(os.path.basename(w) for w in written) or "无"
        return {"ok": True, "msg": "封面已更新（含已有 WebUI 预览）：" + names, "cover": _cover_for(path) or written[0]}

    def mm_health_scan(self, preview=True):
        """模型库体检：缺封面 / 孤儿附属与封面 / 断链目录 / 失效封面索引。

        preview=False 时顺手清理失效的封面索引项——只删索引，不动用户文件；
        孤儿文件与缺封面只报告，删除交给用户。
        """
        global _cover_index, _cover_index_dirty
        try:
            import library_health
            rows = getattr(self, '_model_inventory', None) or getattr(self, 'model_rows', None) or []
            paths = [row.get('path') for row in rows if isinstance(row, dict) and row.get('path')]
            report = library_health.scan(paths, roots=self._models_roots() or [],
                                         cover_index=_cover_index_load())
            if not preview:
                kept, removed = library_health.prune_cover_index(_cover_index_load(), report)
                if removed:
                    _cover_index = kept
                    _cover_index_dirty = True
                    _cover_index_save()
                report['stale_cover_index'] = []
                report['counts']['stale_cover_index'] = 0
                report['cleaned'] = removed
            report['ok'] = True
            return json.dumps(report, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "体检失败: %s" % str(e)[:200]}, ensure_ascii=False)

    def mm_restore_organize(self, preview=True):
        """恢复误整理：日志反向 + 非标准目录扫描。preview=True 只列不执行。
        返回 {ok, count, items:[{src, dest, why}], msg}"""
        import model_manager as mm
        root = (self.cfg.get("models_dir") or "").strip()
        env = self.cfg.get("target_env") or ""
        if not root or not env:
            return {"ok": False, "count": 0, "items": [], "msg": "请先在设置选择 🎯 目标环境"}
        env_map = mm.ENV_DIRS.get(env) or {}
        std_dirs = set(env_map.values())

        items = []
        seen = set()

        def add_item(src, dest, why):
            if src in seen:
                return
            seen.add(src)
            items.append({"src": src, "dest": dest, "why": why})

        # 1) 日志反向恢复（organize_log.json）
        log_path = os.path.join(self._app_dir(), "organize_log.json")
        if os.path.exists(log_path):
            try:
                with open(log_path, "r", encoding="utf-8") as f:
                    logs = json.load(f)
                for entry in reversed(logs or []):
                    src = entry.get("src")
                    dest = entry.get("dest")
                    if not src or not dest:
                        continue
                    if os.path.exists(dest):
                        add_item(dest, src, "日志回退（曾从 %s 移走）" % os.path.basename(src))
            except Exception:
                pass

        # 2) 扫描非标准目录：有 info 的已知类型模型不在标准目录下（多目录各扫一遍）
        known_exts = (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".onnx", ".gguf", ".sft")
        for root in self._models_roots() or [(self.cfg.get("models_dir") or "").strip()]:
            if not root or not os.path.isdir(root):
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                rel = os.path.relpath(dirpath, root)
                top = rel.split(os.sep)[0] if rel != "." else ""
                if top in std_dirs:
                    dirnames[:] = []
                    continue
                for fn in filenames:
                    if not fn.lower().endswith(known_exts):
                        continue
                    fp = os.path.join(dirpath, fn)
                    info_path = mm.find_info_file(fp)
                    if not info_path:
                        continue
                    try:
                        with open(info_path, "r", encoding="utf-8") as f:
                            meta = json.load(f)
                    except Exception:
                        continue
                    mtype = (meta.get("type") or meta.get("model_type") or "").strip()
                    tdir = env_map.get(mtype)
                    if not tdir:
                        continue
                    std_dir = os.path.join(root, tdir)
                    if os.path.normpath(dirpath).startswith(os.path.normpath(std_dir)):
                        continue
                    dest = os.path.join(std_dir, fn)
                    if os.path.exists(dest):
                        continue
                    add_item(fp, dest, "类型「%s」不在标准目录 %s/" % (mtype or "?", tdir))

        if preview:
            return {"ok": True, "count": len(items), "items": items, "msg": "预览完成"}

        # 执行：只移动，不删除
        moved = 0
        fails = []
        for it in items:
            try:
                dest_dir = os.path.dirname(it["dest"])
                os.makedirs(dest_dir, exist_ok=True)
                if os.path.exists(it["dest"]):
                    continue
                shutil.move(it["src"], it["dest"])
                self._relocate_model(it["src"], it["dest"])
                base_src, _ = os.path.splitext(it["src"])
                base_dst, _ = os.path.splitext(it["dest"])
                for ext in mm._SIDE_EXTS:
                    side = base_src + ext
                    if os.path.exists(side):
                        try:
                            shutil.move(side, base_dst + ext)
                        except Exception:
                            pass
                moved += 1
            except Exception as e:
                fails.append("%s (%s)" % (os.path.basename(it["src"]), e))
        return {"ok": True, "count": moved, "items": items,
                "msg": "已恢复 %d 个" % moved + ("；失败: " + "; ".join(fails[:5]) if fails else "")}

    def _app_dir(self):
        import config
        return config.APP_DIR

    def mm_cleanup(self, paths=None):
        rows = self._selected_model_rows(paths)
        if not rows:return {"started":False,"msg":"当前选择没有可处理的模型，请刷新列表重新选择"}
        self.mm_progress = {"running": True, "total": len(rows), "done": 0, "msg": "", "result": 0}

        def work():
            removed = 0
            for r in rows:
                try:
                    removed += model_manager.cleanup_model(r["path"])
                except Exception:
                    pass
                self.mm_progress["done"] += 1
            self.mm_progress["running"] = False
            self.mm_progress["result"] = removed
            self.mm_progress["msg"] = "清理完成（共 %d 项）" % removed

        threading.Thread(target=work, daemon=True).start()
        return {"started": True}

    # ---------------- 反向解析 ----------------
    def rp_add_paths(self, paths):
        if not isinstance(paths,list):return False
        for p in paths:
            p=self._resolve_model_path(p)
            if not p:continue
            if not any(os.path.normcase(self._resolve_model_path(r["path"]))==os.path.normcase(p) for r in self.rp_rows):
                exists=os.path.isfile(p)
                self.rp_rows.append({"path":p,"sha":"","status":"等待" if exists else "文件不存在","model":"" if exists else "文件已改名、移动或删除，请刷新模型列表后重新发送。","version":""})
        return True

    def rp_add_dir(self, d):
        files = model_manager.scan_models(d)
        self.rp_add_paths([f["path"] for f in files])
        return True

    def rp_state(self):
        return self._rp_state

    def rp_remove(self, paths):
        active=set(self._rp_state.get("active_paths") or []) if self._rp_state.get("running") else set()
        self.rp_rows = [r for r in self.rp_rows if r["path"] not in (paths or []) or r["path"] in active]
        return True

    def rp_remove_selected(self, paths):
        """Only remove list entries; never delete models or remove an active lookup."""
        if not isinstance(paths, list): return {"ok": False, "msg": "请选择列表记录"}
        with self._rp_launch_lock:
            before = len(self.rp_rows)
            active = set(self._rp_state.get("active_paths") or []) if self._rp_state.get("running") else set()
            targets = set(p for p in paths if isinstance(p, str))
            skipped = sum(r["path"] in targets and r["path"] in active for r in self.rp_rows)
            self.rp_remove(list(targets))
            return {"ok": True, "removed": before - len(self.rp_rows), "skipped": skipped,
                    "msg": "已移除 %d 条列表记录，保留 %d 条进行中的记录；模型文件不变" % (before-len(self.rp_rows), skipped)}

    def rp_clear(self):
        if self._rp_state.get("running"):return False
        self.rp_rows = []
        self._rp_state = {"running": False, "paused": False, "done": 0, "total": 0}
        return True

    def rp_get_rows(self):
        return self.rp_rows

    @requires_civitai_key("dict")
    def rp_identify_model(self, path):
        """详情入口只启动当前模型，不启动队列中其它待反查模型。"""
        if not isinstance(path,str) or not os.path.isfile(path): return {'started':False,'msg':'当前模型文件不存在'}
        with self._rp_launch_lock:
            if self._rp_state.get('running'): return {'started':False,'msg':'已有反查正在运行，请结束后再识别当前模型'}
            self.rp_add_paths([path])
            return {'started':self.rp_start([path]),'path':path,'msg':'已开始识别当前模型'}

    @requires_civitai_key("bool")
    def rp_start(self, paths=None, only_failed=False):
        with self._rp_launch_lock:
            if self._rp_state["running"]:
                return False
            if paths is not None and not isinstance(paths, list): return False
            selected = {os.path.normcase(self._resolve_model_path(p)) for p in paths if isinstance(p,str)} if paths is not None else None
            tasks = [r for r in self.rp_rows if selected is None or os.path.normcase(os.path.abspath(r['path'])) in selected]
            if only_failed:
                tasks = [r for r in tasks if re.search(r"失败|错误|未收录|文件不存在", str(r.get("status", "")))]
            if not tasks:
                return False
            self._rp_pause_ev.clear()
            self._rp_stop_ev.clear()
            self._rp_state = {"running": True, "paused": False, "done": 0, "total": len(tasks), "scope": "single" if selected is not None and len(tasks)==1 else "batch", "path": tasks[0]["path"] if len(tasks)==1 else "", "progress": 0, "msg": "等待反查", "active_paths": [r["path"] for r in tasks]}
            n = max(1, int(self.cfg.get("hash_threads", 4)))
            lock = threading.Lock()
            idx = [0]

            def worker():
                api = self._new_api()
                while True:
                    if self._rp_stop_ev.is_set():
                        return
                    if self._rp_pause_ev.is_set():
                        self._rp_state["paused"] = True
                        while self._rp_pause_ev.is_set() and not self._rp_stop_ev.is_set():
                            time.sleep(0.2)
                        self._rp_state["paused"] = False
                        if self._rp_stop_ev.is_set():
                            return
                    with lock:
                        i = idx[0]
                        idx[0] += 1
                    if i >= len(tasks):
                        return
                    r = tasks[i]
                    r["path"]=self._resolve_model_path(r["path"])
                    if not os.path.isfile(r["path"]):
                        r["status"]="文件不存在";r["model"]="文件已改名、移动或删除，请刷新模型列表后重新发送。"
                        with lock:self._rp_state["done"]+=1
                        continue
                    r["status"] = "反查中"
                    try:
                        def progress(read, total):
                            if len(tasks)==1:
                                self._rp_state['progress']=min(90,round(90*read/max(1,total)))
                                self._rp_state['msg']='正在计算哈希' if read<total else '正在查询 C站模型信息'
                        res = reverse_parse.reverse_by_hash(
                            r["path"], api, self.cfg,
                            translate_desc=bool(self.cfg.get("auto_translate", True)), progress_cb=progress,
                            cancel_ev=self._rp_stop_ev)
                        if self._rp_stop_ev.is_set() and res.get("error") == "已取消":
                            r["status"] = "已取消"
                        else:
                            r["sha"] = (res["sha256"] or "")[:16] + "…" if res["sha256"] else ""
                            if res["found"]:
                                r["status"] = "成功"
                                r["model"] = (res["model"] or {}).get("name", "")
                                r["version"] = (res["version"] or {}).get("name", "")
                                try:
                                    with open(res['info_path'],encoding='utf-8') as f: info=json.load(f)
                                    if self.cfg.get('download_cover',True):
                                        try:self._ensure_download_preview(r['path'],info)
                                        except Exception:pass  # Cover failure must not undo a successful identification.
                                    creator=info.get('creator');creator=creator.get('username','') if isinstance(creator,dict) else creator or ''
                                    version=info.get('version');version=version.get('name','') if isinstance(version,dict) else version or ''
                                    for row in self.model_rows:
                                        if os.path.normcase(os.path.abspath(row.get('path','')))==os.path.normcase(os.path.abspath(r['path'])):
                                            row.update(info=info,civitai_name=info.get('name',''),author=creator,ver=version,modelId=info.get('modelId') or info.get('id') or '',verId=info.get('versionId') or '',type=info.get('type',''),base=info.get('baseModel',''),trainedWords=info.get('trainedWords') or [])
                                except (OSError,ValueError,KeyError,TypeError): pass
                            else:
                                r["status"] = "未收录" if "404" in res.get("error", "") else "失败"
                                r["model"] = res.get("error", "")
                    except Exception as e:
                        r["status"] = "失败"
                        r["model"] = str(e)[:80]
                    with lock:
                        self._rp_state["done"] += 1

            def run_all():
                pool = [threading.Thread(target=worker, daemon=True) for _ in range(n)]
                for t in pool:
                    t.start()
                for t in pool:
                    t.join()
                self._rp_state["progress"] = 100
                self._rp_state["msg"] = "反查结束"
                self._rp_state["running"] = False

            threading.Thread(target=run_all, daemon=True).start()
            return True


    def rp_pause(self):
        if self._rp_pause_ev.is_set():
            self._rp_pause_ev.clear()
        else:
            self._rp_pause_ev.set()
        return self._rp_pause_ev.is_set()

    def rp_stop(self):
        self._rp_stop_ev.set()
        return True

    # ---------------- 测试 ----------------
    def test_api(self):
        try:
            d = self.api._get("/models", {"limit": 1})
            return {"ok": True, "msg": "API 正常，返回模型数: %d" % len(d.get("items", []))}
        except Exception as e:
            return {"ok": False, "msg": _friendly_api_error(e)}

    def test_translation_service(self, settings=None):
        allowed = ("translation_provider", "translation_protocol", "translation_base_url", "translation_model", "translation_api_key", "baidu_appid", "baidu_key")
        cfg = dict(self.cfg)
        if isinstance(settings, dict):
            cfg.update({k: str(v) for k, v in settings.items() if k in allowed})
        try:
            result = translator.translate("Hello, world.", cfg=cfg, strict=True)
            return {"ok": True, "text": result}
        except Exception:
            return {"ok": False, "error": "translation.failed"}

    def test_baidu(self):
        appid = self.cfg.get("baidu_appid", "").strip()
        key = self.cfg.get("baidu_key", "").strip()
        try:
            out = translator.baidu_translate("Hello, this is a test.", appid, key)
            return {"ok": True, "msg": "翻译结果: %s" % out}
        except Exception as e:
            return {"ok": False, "msg": str(e)}

    # ===== 资源库 =====
    # 薄封装层：sqlite/扫描/校验逻辑全在 media_library（A2）；本段只做 RPC 形状、缩略图与播放 URL。
    # 方法名不带下划线即可被 browser_bridge._rpc 反射调用，无需注册；大数据负载一律 json.dumps 返回
    # （同 get_scan_rows：js_api 大 list 转换会卡死桥接）。
    _MEDIA_IMG_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif")      # 兜底用（§3.1，优先取模块常量）
    _MEDIA_VID_EXTS = (".mp4", ".mov", ".webm", ".mkv")
    _LIB_BATCH_MAX = 2000                              # 单次批量 RPC 的 id 上限，前端按 500 一片

    def _media_lib(self):
        """懒建媒体库实例；media_library.db_path() 变化即重建（测试 patch config.APP_DIR 依赖这条）。"""
        import media_library
        path = media_library.db_path()
        if self.media_lib is None or getattr(self, "_media_lib_path", "") != path:
            self.media_lib = media_library.MediaLibrary(path)
            self._media_lib_path = path
        return self.media_lib

    def _media_roots(self):
        """配置的扫描根（原样保序：不存在的根要留给 MediaLibrary.scan 记 unreachable，不在这里过滤）"""
        roots = self.cfg.get("media_roots") or []
        if isinstance(roots, str):
            roots = [roots]
        return [s for s in (str(r).strip() for r in roots) if s]

    def _media_roots_for_bridge(self):
        """注入给 browser_bridge（A6 的 /api/media 允许目录校验用）；返回列表而非迭代器，桥侧线程独立读取。

        资源库根之外必须并入模型库根：本地视频项交给前端的是 <名>.images/video_XX.mp4 的 file URI，
        浏览器兜底模式要把它换成同源 /api/media?p=（Chromium 拒收 file:/// 子资源）。只放资源库根时
        这一换反而 403——症状与没修一样，只是错从「被拒载」变成「服务端无权访问」，而验收只看前者的话
        就会绿着漏掉（实测：用户配置 models_dirs 四个根、media_roots 为空）。
        单图归档的 Images 子目录也要放行，供「图片归档」页在浏览器模式下加载缩略图。
        两边都是用户自己配置的目录，扩展名白名单、越界与重解析点校验仍由桥层把最后一道。"""
        roots = []
        try:
            roots += list(self._media_roots())
        except Exception:
            pass
        try:
            roots += [r for r in self._models_roots() if r]
        except Exception:
            pass
        try:
            images_dir = self._archive_images_dir()
            if images_dir:
                roots.append(images_dir)
        except Exception:
            pass
        seen = set()
        unique = []
        for root in roots:
            key = os.path.normcase(os.path.abspath(root))
            if key in seen:
                continue
            seen.add(key)
            unique.append(root)
        return unique

    def _lib_exts(self):
        try:
            import media_library
            return (tuple(media_library.IMAGE_EXTS), tuple(media_library.VIDEO_EXTS))
        except Exception:
            return self._MEDIA_IMG_EXTS, self._MEDIA_VID_EXTS

    def _lib_thumb(self, b64):
        b = b64 or ""
        if not b:
            return ""
        return b if b.startswith("data:") else "data:image/jpeg;base64," + b

    def _lib_poster_path(self, media_path):
        """视频海报缓存文件路径；media_library 不可用时返回 ''。"""
        try:
            import media_library
            return media_library.poster_path(media_path) or ""
        except Exception:
            return ""

    def _lib_poster_b64(self, media_path):
        """视频海报缓存 → data URL；无缓存返回 ''（只读缓存文件，A3 绝不在此生成帧）"""
        import base64
        try:
            pp = self._lib_poster_path(media_path)
            if pp and os.path.isfile(pp):
                with open(pp, "rb") as f:
                    return self._lib_thumb(base64.b64encode(f.read(2 * 1024 * 1024 + 1)).decode())
        except Exception:
            pass
        return ""

    def _lib_play_urls(self, path):
        """双 URL：pywebview 页面用 file:///，浏览器模式页面走 /api/media（前端按 __browserMode 挑选）"""
        import pathlib
        import urllib.parse
        ap = os.path.abspath(path or "")
        try:
            local = pathlib.Path(ap).as_uri()
        except Exception:
            local = ""
        try:
            port = int(browser_bridge.port() or 0)
        except Exception:
            port = 0
        http = ("http://127.0.0.1:%d/api/media?p=%s" % (port, urllib.parse.quote(ap))) if port else ""
        return local, http

    def _lib_enrich(self, row):
        """A2 行 → §5.1 items 形状：补 thumb/snippet/url_local/url_http（校验逻辑不在这层）"""
        r = dict(row or {})
        p = str(r.get("path") or "")
        ext = os.path.splitext(p)[1].lower()
        img_exts, vid_exts = self._lib_exts()
        if r.get("kind") == "video" or (not r.get("kind") and ext in vid_exts):
            # 只判存在性：一页 200 行若逐行 base64 读海报（≤2MB/张）会白烧几倍磁盘带宽
            pp = self._lib_poster_path(p)
            r["thumb"] = bool(pp) and os.path.isfile(pp)
        else:
            r["thumb"] = ext in img_exts and os.path.isfile(p)
        if "snippet" not in r:
            r["snippet"] = str(r.get("prompt") or "")[:120]
        local, http = self._lib_play_urls(p)
        r["url_local"], r["url_http"] = local, http
        return r

    def _lib_state_roots(self, res):
        """§5.2 roots 形状：dict 条目原样透传；纯字符串按 ok 包装（兼容 A2 两种回传形态）"""
        out = []
        for item in (res.get("roots") or []):
            if isinstance(item, dict):
                out.append(item)
            elif item:
                out.append({"path": str(item), "status": "ok", "count": 0})
        return out

    def lib_scan(self):
        """后台增量扫描；立即返回，进度轮询 lib_scan_state（模式照抄 scan_models）"""
        roots = self._media_roots()
        exclude = self.cfg.get("media_exclude_dirs") or []
        # 「读 running」与「置 running」必须原子：浏览器模式两个标签页（或 lib_scan 撞上
        # lib_rescan_if_stale）会并发进来，无锁的先后两步会起两个全量 walk 线程，
        # 而败者 finally 里那句 running=False 清掉的正是赢者刚置上的标志。
        with self._lib_scan_lock:
            if self._lib_scan_st["running"]:
                return {"started": False, "msg": "资源库扫描已在进行"}
            # 跨功能互斥照抄 migrate_data_storage：模型库扫描同样全量 walk 磁盘，两者并发会互拖
            if self.mm_scan_state.get("running"):
                return {"started": False, "msg": "模型扫描进行中"}
            if not roots:
                return {"started": False, "msg": "未配置资源目录，请到设置页添加 ComfyUI 输出目录"}
            st = self._lib_scan_st
            # 原地复位同一个 dict，绝不重新绑定：lib_scan_state / scan_models 的互斥检查、
            # 扫描线程的 finally 都必须读到同一个对象，否则「前端停止轮询一个仍在跑的扫描」
            st.update({"running": True, "phase": "walk", "done": 0, "total": 0,
                       "msg": "", "roots": [], "errors": []})
            self._lib_cancel.clear()

        def progress(d):
            if not isinstance(d, dict):
                return
            try:
                st["done"] = int(d.get("done") or 0)
                st["total"] = int(d.get("total") or 0)
            except (TypeError, ValueError, OverflowError):
                pass
            st["phase"] = str(d.get("phase") or st.get("phase") or "")
            st["msg"] = str(d.get("msg") or "")

        def work():
            try:
                res = self._media_lib().scan(roots, exclude=exclude,
                                             progress=progress, cancel=self._lib_cancel.is_set)
                res = res if isinstance(res, dict) else {}
                st["roots"] = self._lib_state_roots(res)
                # 明细折叠行由库侧一次性排布（ERRORS_MAX 条明细 + 1 条折叠说明）：
                # 这里再切一次会把折叠提示挤掉，UI 于是少报（§4.5）
                st["errors"] = [str(e)[:200] for e in (res.get("errors") or [])]
                st["phase"] = "done"
                st["msg"] = "扫描完成：新增 %s · 更新 %s · 共 %s" % (
                    res.get("added", 0), res.get("updated", 0), res.get("total", 0))
                if int(res.get("reparse") or 0) > 0:
                    # 提取语义升级后的第一轮扫描会重解析整片库（真实库 2792 条约 31s），
                    # 不说明的话看起来像卡住或像扫描逻辑坏了
                    st["msg"] += "（升级后补解析 %s 项新字段）" % res.get("reparse")
                skipped = [s for s in (res.get("skipped_roots") or []) if isinstance(s, dict)]
                if skipped:
                    st["msg"] += "（重叠目录已跳过 %d 个：%s）" % (
                        len(skipped), "、".join(str(s.get("path") or "") for s in skipped[:3]))
                if int(res.get("relinked") or 0) > 0:
                    st["msg"] += "（目录搬家已重连 %s 项的收藏与标签）" % res.get("relinked")
                self._lib_last_scan_at = time.time()
            except Exception as e:
                st["msg"] = "扫描失败: %s" % e
            finally:
                st["running"] = False

        threading.Thread(target=work, daemon=True).start()
        return {"started": True, "msg": ""}

    def lib_scan_state(self):
        """轻量轮询状态（不含行数据，避免桥接传输大对象卡死）"""
        st = self._lib_scan_st
        return {"running": bool(st.get("running")), "phase": st.get("phase", ""),
                "done": int(st.get("done") or 0), "total": int(st.get("total") or 0),
                "msg": st.get("msg", ""), "roots": list(st.get("roots") or []),
                "errors": list(st.get("errors") or [])}

    def lib_cancel_scan(self):
        self._lib_cancel.set()
        return {"ok": True}

    def lib_rescan_if_stale(self):
        """页面进入触发：距上次扫描 ≥60s 才起（§7）；库侧 last_scan_at() 存在则优先（跨会话判定）"""
        if not self._media_roots():
            return {"started": False, "reason": "no_roots"}
        if self._lib_scan_st.get("running"):
            return {"started": False, "reason": "running"}
        last = 0.0
        try:
            fn = getattr(self._media_lib(), "last_scan_at", None)
            if callable(fn):
                last = float(fn() or 0)
        except Exception:
            pass
        last = max(last, float(self._lib_last_scan_at or 0))
        if last and time.time() - last < 60:
            return {"started": False, "reason": "fresh"}
        r = self.lib_scan()
        return {"started": bool(r.get("started")),
                "reason": "" if r.get("started") else str(r.get("msg", ""))}

    def _media_root_ids(self):
        """配置根的 root_id 列表；查询层据此排除「已移出配置的根」留下的行。"""
        try:
            import media_library
            return [media_library.root_id(r) for r in self._media_roots()]
        except Exception:
            return []

    def lib_list(self, flt_json):
        """筛选+分页列表，JSON 字符串（§5.2）。sort/group_by 白名单等校验在 A2 层"""
        try:
            flt = json.loads(flt_json or "{}")
            if not isinstance(flt, dict):
                flt = {}
        except Exception:
            return json.dumps({"ok": False, "msg": "筛选参数格式错误",
                               "items": [], "total": 0, "offset": 0, "limit": 0}, ensure_ascii=False)
        # 作用域由服务端决定：客户端传来的 root_ids 一律覆盖，避免前端自行放宽范围
        flt["root_ids"] = self._media_root_ids()
        lib = self._media_lib()
        data = lib.list_items(flt) or {}
        items = [self._lib_enrich(r) for r in (data.get("items") or [])]
        # 翻页续拉不必重算分面：真实库 2799 条 facets ~130ms，占整页 178ms 的大头；
        # 前端只在首屏/筛选变化/写操作后带 with_facets，其余请求直接跳过
        skip_facets = str(flt.get("with_facets", 1)).strip().lower() in ("0", "false", "no", "")
        facets = None
        if not skip_facets:
            facets = data.get("facets")
            if facets is None:
                try:
                    facets = lib.facets(root_ids=flt["root_ids"])
                except Exception:
                    facets = {}
        return json.dumps({"ok": True, "items": items,
                           "total": int(data.get("total") or 0),
                           "offset": int(data.get("offset", flt.get("offset", 0)) or 0),
                           "limit": int(data.get("limit", flt.get("limit", 0)) or 0),
                           "facets": facets or {},
                           "facets_skipped": bool(skip_facets)}, ensure_ascii=False)

    def lib_detail(self, item_id):
        """详情，JSON 字符串；§7 详情边长 800 的预览在这里生成（图片走 _cover_thumb，视频读海报缓存）"""
        d = self._media_lib().detail(item_id)
        if not isinstance(d, dict):
            return json.dumps({"ok": False, "msg": "条目不存在"}, ensure_ascii=False)
        out = self._lib_enrich(d)
        seed = out.get("seed")
        if isinstance(seed, int) and abs(seed) > 2 ** 53:
            out["seed"] = str(seed)          # JS 的 number 超过 2^53 会掉精度，改用字符串原样呈现
        out["exists"] = bool(out.get("path")) and os.path.isfile(out["path"])
        img_exts, _ = self._lib_exts()
        if img_exts and os.path.splitext(str(out.get("path") or ""))[1].lower() in img_exts:
            try:
                thumb_dir = posix_compat.thumb_cache_dir()
            except Exception:
                thumb_dir = None
            out["preview"] = self._lib_thumb(self._cover_thumb(out["path"], out["path"], 800, 0, thumb_dir))
        else:
            out["preview"] = self._lib_poster_b64(str(out.get("path") or ""))
        out["ok"] = True
        return json.dumps(out, ensure_ascii=False)

    def media_workflow_match(self, item_id, limit=5):
        """单条产出 → 工作流库来源匹配（只读；不执行、不联网、不写媒体库）。"""
        try:
            import media_library
            if not os.path.isfile(media_library.db_path()):
                return json.dumps({"ok": False, "msg": "资源库尚未建立，请先扫描媒体目录"},
                                  ensure_ascii=False)
            row = self._media_lib().detail(item_id)
            if not isinstance(row, dict):
                return json.dumps({"ok": False, "msg": "媒体条目不存在"}, ensure_ascii=False)
            path = str(row.get("path") or "")
            ext = str(row.get("ext") or os.path.splitext(path)[1] or "")
            if not path or not os.path.isfile(path):
                return json.dumps({
                    "ok": True, "reason": "missing_file", "matches": [],
                    "warnings": ["文件已不在磁盘上，无法读取内嵌工作流"],
                }, ensure_ascii=False)
            import media_meta
            import workflow_match
            meta = media_meta.extract(path, ext)
            extra = meta.get("extra") if isinstance(meta.get("extra"), dict) else {}
            classes = [str(x) for x in (extra.get("node_types") or [])
                       if str(x or "").strip()]
            models = [str(x) for x in (meta.get("models") or []) if str(x or "").strip()]
            scan = self._workflow_usage_scan(False)
            rows = [r for r in (scan.get("items") or []) if isinstance(r, dict)]
            out = workflow_match.match(classes, models, rows, limit=limit)
            out["media"] = {
                "id": row.get("id"),
                "path": path,
                "filename": str(row.get("filename") or os.path.basename(path)),
                "has_meta": bool(meta.get("has_meta")),
                "meta_source": str(meta.get("meta_source") or ""),
                "graph_nodes": int(extra.get("graph_nodes") or 0),
                "node_count": len(classes),
                "models": models[:20],
            }
            warnings = [str(w)[:200] for w in (scan.get("warnings") or []) if str(w).strip()]
            if scan.get("truncated"):
                warnings.append("工作流扫描已达上限，匹配只覆盖已扫描的文件")
            note = str(meta.get("note") or "").splitlines()
            if classes and note and note[0]:
                warnings.append("元数据解析备注：" + note[0][:160])
            out["warnings"] = list(dict.fromkeys(warnings))
            out["workflows_scanned"] = len(rows)
            return json.dumps(out, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "来源匹配失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    def media_cache_plan(self):
        """只读媒体缓存计划：孤儿海报与无主 .images；不建目录、不删文件。"""
        try:
            import media_cache
            import media_library
            warnings = []
            valid_paths, missing_paths = [], []
            has_db = os.path.isfile(media_library.db_path())
            if has_db:
                data = self._media_lib().paths_for_cache()
                valid_paths = list(data.get("valid") or [])
                missing_paths = list(data.get("missing") or [])
            if has_db and (valid_paths or missing_paths):
                posters = media_cache.orphan_posters(
                    os.path.join(config.APP_DIR, "media_posters"), valid_paths, missing_paths)
            else:
                posters = {"posters": [], "retained_missing": [], "scanned": 0,
                           "truncated": False,
                           "warnings": ["资源库没有可用的媒体行，暂不判定海报孤儿"]}
                if not has_db:
                    warnings.append("资源库尚未建立")
            img_exts, vid_exts = self._lib_exts()
            images = media_cache.orphan_images_dirs(
                self._media_roots(), tuple(img_exts) + tuple(vid_exts))
            poster_bytes = sum(int(item.get("size") or 0) for item in posters["posters"])
            image_bytes = sum(int(item.get("size") or 0) for item in images["dirs"])
            warnings.extend(posters["warnings"])
            warnings.extend(images["warnings"])
            return json.dumps({
                "ok": True, "checked_at": int(time.time()),
                "poster_dir": os.path.join(config.APP_DIR, "media_posters"),
                "roots": self._media_roots(),
                "orphans": {"posters": posters["posters"], "images": images["dirs"]},
                "retained_missing": posters["retained_missing"],
                "totals": {"posters": len(posters["posters"]), "poster_bytes": poster_bytes,
                           "images": len(images["dirs"]), "image_bytes": image_bytes,
                           "bytes": poster_bytes + image_bytes,
                           "count": len(posters["posters"]) + len(images["dirs"])},
                "coverage": {"poster_scanned": posters["scanned"],
                             "dirs_scanned": images["scanned"],
                             "truncated": bool(posters["truncated"] or images["truncated"])},
                "warnings": list(dict.fromkeys(warnings)),
            }, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "媒体缓存计划生成失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    def media_cache_recycle(self, paths, confirm=False):
        """只回收当前计划中的孤儿海报/无主 .images；整批校验，移入回收站。"""
        try:
            import media_cache
            ps = list(dict.fromkeys(str(p).strip() for p in (paths or [])
                                    if str(p or "").strip()))
            if not ps:
                return json.dumps({"ok": False, "msg": "没有要回收的缓存项"},
                                  ensure_ascii=False)
            if len(ps) > media_cache.MAX_PLAN_ITEMS:
                return json.dumps({"ok": False,
                                   "msg": "一次最多回收 %d 项" % media_cache.MAX_PLAN_ITEMS},
                                  ensure_ascii=False)
            plan = json.loads(self.media_cache_plan())
            if not plan.get("ok"):
                return json.dumps(plan, ensure_ascii=False)
            allowed = media_cache.allowed_items(plan)
            display = media_cache.plan_paths(plan)
            poster_dir = os.path.normcase(os.path.abspath(plan.get("poster_dir") or ""))
            roots = [os.path.normcase(os.path.abspath(root))
                     for root in (plan.get("roots") or []) if str(root or "").strip()]
            img_exts, vid_exts = self._lib_exts()
            exts = tuple(img_exts) + tuple(vid_exts)
            rejected, resolved = [], []
            for text in ps:
                real = os.path.normcase(os.path.abspath(text))
                kind = allowed.get(real)
                reason = ""
                if not kind:
                    reason = "不在当前回收计划中"
                elif kind == "poster":
                    if os.path.dirname(real) != poster_dir:
                        reason = "海报路径不在缓存目录内"
                    elif media_cache._is_reparse(real) or not os.path.isfile(real):
                        reason = "文件不存在或为链接"
                else:
                    if not any(real == root or real.startswith(root + os.sep)
                               for root in roots):
                        reason = "目录不在媒体根内"
                    elif media_cache._is_reparse(real) or not os.path.isdir(real):
                        reason = "目录不存在或为链接"
                    else:
                        base = real[:-len(".images")]
                        if any(os.path.isfile(base + ext) for ext in exts):
                            reason = "同名媒体已出现，目录不再是无主"
                if reason:
                    rejected.append({"path": text, "reason": reason})
                else:
                    resolved.append(display.get(real) or os.path.abspath(text))
            if rejected:
                return json.dumps({"ok": False, "rejected": rejected[:50],
                                   "msg": "有 %d 个缓存项不再符合回收条件；未执行任何操作"
                                          % len(rejected)}, ensure_ascii=False)
            if not confirm:
                return json.dumps({"ok": False, "need_confirm": True, "paths": resolved,
                                   "msg": "回收会把缓存移入回收站，确认后才执行"},
                                  ensure_ascii=False)
            self._trash_paths_timed(resolved)
            removed = [path for path in resolved if not os.path.exists(path)]
            failed = [path for path in resolved if os.path.exists(path)]
            msg = ("已移入回收站 %d 项" % len(removed)) if removed else "没有缓存项被移除"
            if failed:
                msg += "，%d 项失败（已保留）" % len(failed)
            return json.dumps({"ok": True, "removed": removed, "failed": failed,
                               "msg": msg}, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "媒体缓存回收失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    # ---------------- 模型归档与恢复 ----------------

    def _archive_manifest_file(self):
        return os.path.join(config.APP_DIR, "model_archive.json")

    def _archive_forbidden(self):
        out = [str(getattr(config, "APP_DIR", "") or "")]
        install = str(getattr(config, "INSTALL_DIR", "") or "")
        if install and not getattr(sys, "frozen", False):
            out.append(install)
        return [item for item in out if item]

    def _archive_state(self):
        import model_archive
        data = model_archive.load_manifest(self._archive_manifest_file())
        listing = model_archive.manifest_listing(data)
        return {
            "ok": True,
            "archive_dir": str(self.cfg.get("archive_dir") or ""),
            "archive": model_archive.dir_state(
                self.cfg.get("archive_dir"), self._models_roots(), self._archive_forbidden()),
            "manifest_path": self._archive_manifest_file(),
            "items": listing,
            "totals": {
                "count": len(listing),
                "bytes": sum(int(item["size"]) for item in listing),
                "restorable": sum(1 for item in listing if item["restorable"]),
            },
            "unsupported": bool(data.get("unsupported")),
            "warnings": list(data.get("warnings") or []),
        }

    def model_archive_state(self):
        """只读：归档目录状态 + 已归档清单（含是否可恢复）。"""
        try:
            return json.dumps(self._archive_state(), ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "读取模型归档失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    def model_archive_settings(self, archive_dir=None):
        """保存归档根；目录必须存在、非链接、不在模型根/源码/应用数据目录内。"""
        try:
            import model_archive
            if archive_dir is None:
                return json.dumps(self._archive_state(), ensure_ascii=False)
            text = str(archive_dir or "").strip()
            if text:
                state = model_archive.dir_state(text, self._models_roots(),
                                                self._archive_forbidden(), check_write=True)
                if not state["valid"]:
                    return json.dumps({"ok": False, "msg": state["reason"]},
                                      ensure_ascii=False)
                text = state["dir"]
            self.cfg["archive_dir"] = text
            config.normalize_ui_preferences(self.cfg)
            if not config.save(self.cfg):
                return json.dumps({"ok": False, "msg": "归档目录设置写入失败"},
                                  ensure_ascii=False)
            out = self._archive_state()
            out["msg"] = "归档目录已保存" if text else "已关闭模型归档"
            return json.dumps(out, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "保存归档目录失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    def model_archive_plan(self, paths=None):
        """只读归档计划；不传路径时只在使用画像可靠时列出未使用模型。"""
        try:
            import model_archive
            explicit = []
            if isinstance(paths, (list, tuple)):
                explicit = list(dict.fromkeys(str(p).strip() for p in paths
                                              if str(p or "").strip()))
            usage = self._model_usage_data(False, 0)
            coverage = usage.get("coverage") or {}
            reliable = bool(coverage.get("unused_reliable"))
            unused = [str(item.get("path") or "") for item in (usage.get("unused") or [])
                      if str(item.get("path") or "").strip()]
            notes = [str(n) for n in (coverage.get("notes") or []) if str(n).strip()]
            if explicit:
                candidates = explicit
            elif reliable:
                candidates = unused
            else:
                candidates = []
                notes.append("引用覆盖不完整，未自动列出未使用模型；请勾选后手动归档。")
            data = model_archive.load_manifest(self._archive_manifest_file())
            index, index_warnings = model_integrity.load_index(self._hash_index_path())
            finals, parts = self._hash_active_paths()
            out = model_archive.plan(
                candidates, getattr(self, "model_rows", []) or [], self._models_roots(),
                self.cfg.get("archive_dir"), active_paths=finals | parts,
                manifest=data, hashes=index.get("entries") or {},
                forbidden=self._archive_forbidden())
            out.update({
                "ok": True, "explicit": bool(explicit), "reliable": reliable,
                "unused": {"count": len(unused), "reliable": reliable},
                "notes": notes,
                "warnings": list(dict.fromkeys(
                    list(out.get("warnings") or []) + index_warnings
                    + list(data.get("warnings") or []))),
            })
            return json.dumps(out, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "归档计划生成失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    def _archive_invalidate(self, paths, sync_index=False):
        keys = {os.path.normcase(os.path.abspath(str(p))) for p in paths or []}
        def drop(rows):
            return [row for row in (rows or [])
                    if os.path.normcase(os.path.abspath(str(row.get("path") or ""))) not in keys]
        inventory = getattr(self, "_model_inventory", None)
        if inventory is not None:
            self._model_inventory = drop(inventory)
        else:
            self.model_rows = drop(getattr(self, "model_rows", None))
        cache = getattr(self, "_model_scan_cache", None)
        if isinstance(cache, dict):
            # 否则下次全量扫描会把归档掉的行当作缓存命中再放回来
            for cached_path in list(cache):
                try:
                    if os.path.normcase(os.path.abspath(str(cached_path))) in keys:
                        cache.pop(cached_path, None)
                except (TypeError, ValueError, OSError):
                    continue
        if isinstance(getattr(self, "mm_scan_state", None), dict):
            # 可见性过滤要基于全量库存重算；直接改 model_rows 会漏掉库存副本
            self._apply_model_visibility()
        elif inventory is not None:
            self.model_rows = self._model_inventory
        self._model_index_cache = None
        if sync_index:
            self._model_index_sync(prune=True)
        self._model_index_key = None
        self._model_index_rows = None
        self._workflow_usage_cache = None

    def model_archive_apply(self, paths, confirm=False):
        """归档勾选的模型（主文件 + 已知侧车）；需确认，整批校验，失败回滚。"""
        try:
            import model_archive
            explicit = list(dict.fromkeys(str(p).strip() for p in (paths or [])
                                          if str(p or "").strip()))
            if not explicit:
                return json.dumps({"ok": False, "msg": "没有选择要归档的模型"},
                                  ensure_ascii=False)
            plan = json.loads(self.model_archive_plan(explicit))
            if not plan.get("ok"):
                return json.dumps(plan, ensure_ascii=False)
            if not (plan.get("archive") or {}).get("valid"):
                return json.dumps({"ok": False,
                                   "msg": (plan.get("archive") or {}).get("reason")
                                          or "归档目录不可用"}, ensure_ascii=False)
            if plan.get("rejected"):
                return json.dumps({"ok": False, "rejected": plan["rejected"][:50],
                                   "msg": "有 %d 个模型不符合归档条件；未执行任何操作"
                                          % len(plan["rejected"])}, ensure_ascii=False)
            items = plan.get("items") or []
            if not items:
                return json.dumps({"ok": False, "msg": "没有可归档的模型"},
                                  ensure_ascii=False)
            if not confirm:
                return json.dumps({
                    "ok": False, "need_confirm": True,
                    "paths": [item["path"] for item in items],
                    "targets": [item["target"] for item in items],
                    "totals": plan.get("totals") or {},
                    "msg": "归档会把模型与已知侧车移到归档目录；确认后才执行",
                }, ensure_ascii=False)
            out = model_archive.apply(items, self._archive_manifest_file())
            if out.get("ok"):
                self._archive_invalidate(out.get("archived") or [], sync_index=True)
                self._ops_record(
                    "archive", "归档 %d 个模型" % len(items),
                    [{"old": item.get("path"), "new": item.get("target")} for item in items],
                    True, {"manifest": "model_archive.json"})
                out["state"] = self._archive_state()
                out["msg"] = "已归档 %d 个模型（可随时恢复）" % int(out.get("count") or 0)
            return json.dumps(out, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "模型归档失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    def model_archive_restore(self, paths, confirm=False):
        """从归档清单恢复勾选的模型；需确认，原位置冲突整批拒绝。"""
        try:
            import model_archive
            keys = list(dict.fromkeys(str(p).strip() for p in (paths or [])
                                      if str(p or "").strip()))
            if not keys:
                return json.dumps({"ok": False, "msg": "没有选择要恢复的模型"},
                                  ensure_ascii=False)
            data = model_archive.load_manifest(self._archive_manifest_file())
            if data.get("unsupported"):
                return json.dumps({"ok": False, "msg": "归档清单版本不支持，未执行任何操作"},
                                  ensure_ascii=False)
            plan = model_archive.restore_candidates(data, keys)
            if plan["rejected"]:
                return json.dumps({"ok": False, "rejected": plan["rejected"][:50],
                                   "msg": "有 %d 个模型不再符合恢复条件；未执行任何操作"
                                          % len(plan["rejected"])}, ensure_ascii=False)
            items = plan["items"]
            if not items:
                return json.dumps({"ok": False, "msg": "没有可恢复的模型"},
                                  ensure_ascii=False)
            if not confirm:
                return json.dumps({
                    "ok": False, "need_confirm": True,
                    "paths": [item["path"] for item in items],
                    "totals": plan.get("totals") or {},
                    "msg": "恢复会把归档文件移回原位置；确认后才执行",
                }, ensure_ascii=False)
            out = model_archive.apply_restore(items, self._archive_manifest_file())
            if out.get("ok"):
                self._archive_invalidate([], sync_index=True)
                out["state"] = self._archive_state()
                out["msg"] = "已恢复 %d 个模型；重新扫描模型库后可见" % int(out.get("count") or 0)
            return json.dumps(out, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "msg": "模型恢复失败：%s" % str(e)[:200]},
                              ensure_ascii=False)

    def lib_get_thumbs(self, paths_json, size=320):
        """批量缩略图 JSON 字符串 {path: dataURL|""}；单次 40 路径上限（§7），超出截断。
        图片复用 _cover_thumb(媒体文件同时作命名空间键与源)——缓存键 sha1(abspath)+mtime+size
        落 thumb_cache_dir()，与模型封面共库，零新增缓存代码；视频只读海报缓存，无则 ""。"""
        try:
            paths = json.loads(paths_json or "[]")
        except Exception:
            paths = []
        try:
            size = int(size or 320)
        except (TypeError, ValueError, OverflowError):
            size = 320
        try:
            thumb_dir = posix_compat.thumb_cache_dir()
        except Exception:
            thumb_dir = None
        img_exts, _ = self._lib_exts()
        out = {}
        with self._lib_thumb_sem:
            for p in [x for x in (paths or []) if isinstance(x, str) and x][:40]:
                try:
                    if os.path.splitext(p)[1].lower() in img_exts:
                        out[p] = self._lib_thumb(self._cover_thumb(p, p, size, 0, thumb_dir))
                    else:
                        out[p] = self._lib_poster_b64(p)
                except Exception:
                    out[p] = ""
        return json.dumps(out, ensure_ascii=False)

    def _lib_within_roots(self, real_normpath):
        """绝对路径（已 realpath+normcase）是否落在配置的某个媒体根之内。

        两侧都 normcase：与 browser_bridge._media_within_roots 保持一致，否则 Windows 上
        配置写成 D:\\Out 而扫到的是 D:\\out\\a.png 时，这里会误判「不在资源目录内」而拒绝合法海报写入。
        """
        for root in self._media_roots():
            try:
                if not root or not isinstance(root, str):
                    continue
                rr = os.path.normcase(os.path.realpath(root))
                while len(rr) > 1 and rr.endswith(("/", "\\")) and rr not in ("\\", "/"):
                    rr = rr[:-1]
                prefix = rr if rr.endswith(("/", "\\")) else rr + os.sep
                if real_normpath == rr or real_normpath.startswith(prefix):
                    return True
            except Exception:
                continue
        return False

    def lib_save_poster(self, path, data_b64):
        """前端 canvas 抓帧回传海报（§7：长边 640 / q0.82 / ≤2MB）。只写 poster_path 缓存文件。"""
        import base64
        try:
            import media_library
        except Exception:
            return {"ok": False, "msg": "资源库模块不可用"}
        ext = os.path.splitext(str(path or ""))[1].lower()
        _, vid_exts = self._lib_exts()
        if ext not in vid_exts:
            return {"ok": False, "msg": "仅视频可回传海报"}
        # 防越权写文件：入库登记 + 位于配置的媒体根之内，两道都要过
        try:
            lib = self._media_lib()
            if not self._lib_within_roots(os.path.normcase(os.path.realpath(os.path.abspath(path)))):
                return {"ok": False, "msg": "路径不在资源目录内"}
            check = getattr(lib, "get_item_by_path", None)
            if callable(check) and not check(path):
                return {"ok": False, "msg": "路径未入库"}
            b = str(data_b64 or "")
            if "," in b[:64] and b.strip().lower().startswith("data:"):
                b = b.split(",", 1)[1]
            raw = base64.b64decode(b)
            if not raw:
                return {"ok": False, "msg": "海报为空"}
            # 落盘与 2MB 上限、has_poster 同步都归 media_library.set_poster（海报缓存是库的一侧资产）
            return self._media_lib().set_poster(path, raw)
        except Exception as e:
            return {"ok": False, "msg": "保存海报失败: %s" % e}

    def lib_set_star(self, item_id, on):
        return {"ok": True, "starred": bool(self._media_lib().set_star(item_id, bool(on)))}

    def lib_set_tags(self, item_id, tag_ids_json):
        try:
            ids = json.loads(tag_ids_json or "[]")
        except Exception:
            return {"ok": False, "msg": "标签参数格式错误"}
        tags = self._media_lib().set_tags(item_id, ids)
        return {"ok": True, "tags": tags if tags is not None else []}

    def _lib_batch_ids(self, ids_json):
        """批量 RPC 的入参闸门：必须是 id 数组，且单次有上限（前端按 500 一批分片）。"""
        try:
            raw = json.loads(ids_json or "[]")
        except Exception:
            return None, "参数格式错误"
        if not isinstance(raw, list):
            return None, "参数必须是数组"
        ids = []
        for x in raw:
            try:
                n = int(x)
            except (TypeError, ValueError):
                continue
            if n > 0 and n not in ids:
                ids.append(n)
        if not ids:
            return None, "未选择任何条目"
        if len(ids) > self._LIB_BATCH_MAX:
            return None, "单次最多 %d 项，请分片提交" % self._LIB_BATCH_MAX
        return ids, ""

    def lib_set_star_batch(self, ids_json, on):
        ids, msg = self._lib_batch_ids(ids_json)
        if ids is None:
            return {"ok": False, "msg": msg, "count": 0}
        return {"ok": True, "count": int(self._media_lib().set_starred(ids, bool(on)) or 0)}

    def lib_tag_add_batch(self, ids_json, tag_ids_json):
        return self._lib_tag_batch(ids_json, tag_ids_json, add=True)

    def lib_tag_remove_batch(self, ids_json, tag_ids_json):
        return self._lib_tag_batch(ids_json, tag_ids_json, add=False)

    def _lib_tag_batch(self, ids_json, tag_ids_json, add):
        ids, msg = self._lib_batch_ids(ids_json)
        if ids is None:
            return {"ok": False, "msg": msg, "tags": {}}
        try:
            tag_ids = json.loads(tag_ids_json or "[]")
        except Exception:
            return {"ok": False, "msg": "标签参数格式错误", "tags": {}}
        lib = self._media_lib()
        tags = lib.add_tags(ids, tag_ids) if add else lib.remove_tags(ids, tag_ids)
        return {"ok": True, "count": len(ids), "tags": tags or {}}

    def lib_export_annotations(self):
        """§18 导出收藏与标签：返回 {ok, data}，data 由前端存成 .json 文件（身份键是库内相对路径）。"""
        try:
            data = self._media_lib().export_annotations()
        except Exception as e:
            return {"ok": False, "msg": "导出失败: %s" % e}
        return {"ok": True, "count": len(data.get("items") or []), "data": data}

    def lib_import_annotations(self, payload_json, dry_run=True):
        """§18 导入标注档案：默认先试算（dry_run），前端确认后才写。只补不删。"""
        try:
            payload = json.loads(payload_json or "{}")
        except Exception:
            return {"ok": False, "msg": "档案格式错误（不是 JSON）"}
        if not isinstance(payload, dict):
            return {"ok": False, "msg": "档案格式错误（顶层不是对象）"}
        if len(json.dumps(payload)) > 32 * 1024 * 1024:
            return {"ok": False, "msg": "档案过大（>32MB）"}
        try:
            stats = self._media_lib().import_annotations(payload, bool(dry_run))
        except Exception as e:
            return {"ok": False, "msg": "导入失败: %s" % e}
        if stats.get("msg"):
            return dict({"ok": False}, **stats)      # 库层认出的坏档案绝不能报成功
        return dict({"ok": bool(stats.get("matched", 0) > 0 or stats.get("dry_run"))}, **stats)

    def lib_delete_batch(self, ids_json):
        """批量删除：一次回收站调用 + 逐行 mark_gone；只回收媒体本体，绝不连带共用的 .json。"""
        ids, msg = self._lib_batch_ids(ids_json)
        if ids is None:
            return {"ok": False, "msg": msg, "deleted": 0}
        lib = self._media_lib()
        paths = []
        hit = []
        missing = 0
        for item_id in ids:
            item = lib.get_item(item_id)
            if not isinstance(item, dict):
                missing += 1
                continue
            p = str(item.get("path") or "").strip()
            if not p or not os.path.isfile(p):
                missing += 1
                continue
            paths.append(p)
            hit.append((item_id, p))
        if not hit:
            return {"ok": False, "msg": "选中项都没有可删除的文件", "deleted": 0}
        try:
            if posix_compat.IS_WINDOWS:
                ok = _recycle_to_trash([p for _i, p in hit])
            else:
                ok = posix_compat.trash([p for _i, p in hit])
        except Exception as e:
            return {"ok": False, "msg": "删除失败: %s" % e, "deleted": 0}
        if not ok:
            return {"ok": False, "msg": "删除失败", "deleted": 0}
        for item_id, _p in hit:
            try:
                lib.mark_gone(item_id)
            except Exception:
                pass                             # 文件已进回收站，行标记失败不回滚删除
        return {"ok": True, "deleted": len(hit), "missing": missing}

    def _lib_image_dup_rows(self):
        """在册图片行，且只保留仍在当前资源根内的真实路径。"""
        rows = self._media_lib().image_rows_for_duplicates()
        allowed = []
        outside = 0
        for row in rows:
            path = str(row.get("path") or "")
            try:
                real = os.path.normcase(os.path.realpath(path))
            except Exception:
                outside += 1
                continue
            if self._lib_within_roots(real):
                allowed.append(row)
            else:
                outside += 1
        return allowed, outside

    def lib_dup_plan(self, threshold=8, refresh=False):
        """近重复图片只读计划：dHash 指纹缓存 + 分组；不写库、不删文件。

        唯一写盘是 APP_DIR 下的指纹缓存（原子替换）；媒体、海报与资源库数据库都不动。
        """
        try:
            import media_duplicates
            allowed, outside = self._lib_image_dup_rows()
            cache_path = os.path.join(config.APP_DIR, "media_dup_index.json")
            cache, warnings = media_duplicates.load_cache(cache_path)
            result = media_duplicates.plan(
                allowed, cache.get("entries") or {},
                threshold=threshold, refresh=bool(refresh))
            updates = result.pop("cache_updates", {}) or {}
            entries = dict(cache.get("entries") or {})
            entries.update(updates)
            active = {media_duplicates.norm_path(row.get("path")) for row in allowed}
            warnings.extend(result.get("warnings") or [])
            if (updates or len(entries) > media_duplicates.MAX_INDEX_FILES
                    or any(key not in active for key in entries)):
                warnings.extend(media_duplicates.save_cache(cache_path, entries, active))
            if outside:
                warnings.insert(0, "有 %d 张图片不在当前资源目录内，未参与检测" % outside)
            result["warnings"] = warnings
            result["ok"] = True
            return result
        except Exception as e:
            return {"ok": False, "msg": "近重复检测失败: %s" % str(e)[:200],
                    "groups": [], "totals": {}, "truncated": {}, "warnings": []}

    def lib_similar(self, item_id, limit=20, refresh=False):
        """以图找相似：只读比较 dHash，唯一写盘是 APP_DIR 下的指纹缓存。"""
        try:
            import media_duplicates
            try:
                wanted = int(item_id)
            except (TypeError, ValueError):
                wanted = 0
            item = self._media_lib().get_item(wanted) if wanted > 0 else None
            if not isinstance(item, dict) or str(item.get("kind") or "") != "image":
                return {"ok": False, "msg": "只能对资源库里的图片找相似",
                        "target": None, "matches": [], "totals": {},
                        "truncated": {}, "warnings": []}
            allowed, outside = self._lib_image_dup_rows()
            cache_path = os.path.join(config.APP_DIR, "media_dup_index.json")
            cache, warnings = media_duplicates.load_cache(cache_path)
            result = media_duplicates.similar(
                allowed, cache.get("entries") or {}, wanted,
                limit=limit, refresh=bool(refresh))
            updates = result.pop("cache_updates", {}) or {}
            entries = dict(cache.get("entries") or {})
            entries.update(updates)
            active = {media_duplicates.norm_path(row.get("path")) for row in allowed}
            warnings.extend(result.get("warnings") or [])
            if (updates or len(entries) > media_duplicates.MAX_INDEX_FILES
                    or any(key not in active for key in entries)):
                warnings.extend(media_duplicates.save_cache(cache_path, entries, active))
            if outside:
                warnings.insert(0, "有 %d 张图片不在当前资源目录内，未参与比较" % outside)
            result["warnings"] = warnings
            return result
        except Exception as e:
            return {"ok": False, "msg": "相似图片检测失败: %s" % str(e)[:200],
                    "target": None, "matches": [], "totals": {},
                    "truncated": {}, "warnings": []}

    def lib_smart_albums(self):
        """只读相册列表：每个相册用现有 lib_list 计数，不复制/移动任何文件。"""
        try:
            import smart_albums
            path = os.path.join(config.APP_DIR, "smart_albums.json")
            lib = self._media_lib()

            def count(filters):
                return int(lib.list_items(dict(filters, limit=1)).get("total") or 0)

            return smart_albums.list_albums(path, count)
        except Exception as e:
            return {"ok": False, "albums": [], "total": 0, "truncated": False,
                    "warnings": ["读取相册失败: %s" % str(e)[:200]]}

    def lib_smart_album_save(self, name, flt_json, confirm=False):
        """保存当前筛选为相册；confirm=False 只返回预览，确认后才写 JSON。"""
        try:
            filters = json.loads(flt_json or "{}")
        except Exception:
            return {"ok": False, "msg": "筛选条件格式错误（不是 JSON）", "action": "", "album": None}
        try:
            import smart_albums
            path = os.path.join(config.APP_DIR, "smart_albums.json")
            return smart_albums.save_album(path, name, filters, dry_run=not bool(confirm))
        except Exception as e:
            return {"ok": False, "msg": "保存相册失败: %s" % str(e)[:200],
                    "action": "", "album": None}

    def lib_smart_album_delete(self, name, confirm=False):
        """删除相册配置；confirm=False 只返回预览，不碰媒体文件。"""
        try:
            import smart_albums
            path = os.path.join(config.APP_DIR, "smart_albums.json")
            return smart_albums.delete_album(path, name, dry_run=not bool(confirm))
        except Exception as e:
            return {"ok": False, "msg": "删除相册失败: %s" % str(e)[:200], "deleted": 0}

    def lib_collections(self):
        """只读手动合集列表；计数只统计在场条目。"""
        try:
            result = self._media_lib().collections()
            result["ok"] = True
            return result
        except Exception as e:
            return {"ok": False, "items": [], "truncated": False,
                    "warnings": ["读取合集失败: %s" % str(e)[:200]]}

    def lib_collection_save(self, name, collection_id=0):
        """新建或重命名合集；只写索引，不碰媒体文件。"""
        try:
            return self._media_lib().collection_save(name, collection_id)
        except Exception as e:
            return {"ok": False, "msg": "保存合集失败: %s" % str(e)[:200]}

    def lib_collection_delete(self, collection_id, confirm=False):
        """删除合集；confirm=False 只返回预览。"""
        try:
            lib = self._media_lib()
            if not bool(confirm):
                listing = lib.collections().get("items") or []
                item = next((row for row in listing
                             if str(row.get("id")) == str(collection_id)), None)
                if item is None:
                    return {"ok": False, "msg": "合集不存在"}
                return {"ok": True, "need_confirm": True, "collection": item,
                        "msg": "将删除合集「%s」（只删配置关联，不删除任何媒体文件）" % item["name"]}
            return lib.collection_delete(collection_id)
        except Exception as e:
            return {"ok": False, "msg": "删除合集失败: %s" % str(e)[:200]}

    def lib_collection_add(self, collection_id, ids_json, confirm=False):
        """把勾选条目加入合集；confirm=False 只返回预览。"""
        ids, msg = self._lib_batch_ids(ids_json)
        if ids is None:
            return {"ok": False, "msg": msg, "added": 0, "rejected": []}
        try:
            lib = self._media_lib()
            if not bool(confirm):
                listing = lib.collections().get("items") or []
                item = next((row for row in listing
                             if str(row.get("id")) == str(collection_id)), None)
                if item is None:
                    return {"ok": False, "msg": "合集不存在", "added": 0, "rejected": []}
                return {"ok": True, "need_confirm": True, "collection": item, "count": len(ids),
                        "msg": "将把已选的 %d 项加入合集「%s」" % (len(ids), item["name"])}
            return lib.collection_add(collection_id, ids)
        except Exception as e:
            return {"ok": False, "msg": "加入合集失败: %s" % str(e)[:200],
                    "added": 0, "rejected": []}

    def lib_collection_remove(self, collection_id, ids_json, confirm=False):
        """从合集中移出勾选条目；confirm=False 只返回预览。"""
        ids, msg = self._lib_batch_ids(ids_json)
        if ids is None:
            return {"ok": False, "msg": msg, "removed": 0}
        try:
            lib = self._media_lib()
            if not bool(confirm):
                listing = lib.collections().get("items") or []
                item = next((row for row in listing
                             if str(row.get("id")) == str(collection_id)), None)
                if item is None:
                    return {"ok": False, "msg": "合集不存在", "removed": 0}
                return {"ok": True, "need_confirm": True, "collection": item, "count": len(ids),
                        "msg": "将从合集「%s」移出 %d 项（不删除媒体文件）" % (item["name"], len(ids))}
            return lib.collection_remove(collection_id, ids)
        except Exception as e:
            return {"ok": False, "msg": "移出合集失败: %s" % str(e)[:200], "removed": 0}

    def lib_missing_plan(self):
        """缺失行只读清单；不扫盘、不改库。"""
        try:
            return self._media_lib().missing_plan()
        except Exception as e:
            return {"ok": False, "msg": "生成缺失清单失败: %s" % e, "items": [],
                    "total": 0, "shown": 0, "truncated": False, "stats": {}, "warnings": []}

    def lib_missing_relink(self, ids_json, confirm=False):
        """把缺失行的收藏/标签重连到 1:1 新行；confirm=False 只返回预览。"""
        ids, msg = self._lib_batch_ids(ids_json)
        if ids is None:
            return {"ok": False, "msg": msg, "relinked": 0, "items": [], "rejected": []}
        try:
            result = self._media_lib().missing_relink(ids, dry_run=not bool(confirm))
        except Exception as e:
            return {"ok": False, "msg": "重连失败: %s" % e, "relinked": 0, "items": [], "rejected": []}
        if result.get("ok") and not confirm:
            result["need_confirm"] = True
            result["msg"] = "预览：将重连 %d 条缺失行；确认后才写入" % int(result.get("relinked") or 0)
        return result

    def lib_missing_purge(self, ids_json, confirm=False):
        """删除缺失索引行；confirm=False 只返回预览，文件与海报不受影响。"""
        ids, msg = self._lib_batch_ids(ids_json)
        if ids is None:
            return {"ok": False, "msg": msg, "purged": 0, "items": [], "rejected": []}
        try:
            result = self._media_lib().missing_purge(ids, dry_run=not bool(confirm))
        except Exception as e:
            return {"ok": False, "msg": "清理缺失行失败: %s" % e, "purged": 0,
                    "items": [], "rejected": []}
        if result.get("ok") and not confirm:
            result["need_confirm"] = True
            result["msg"] = "预览：将删除 %d 条缺失索引行（不删除文件）；确认后才写入" % int(
                result.get("purged") or 0)
        return result

    def media_health_report(self):
        """媒体健康汇总：缺失、断链候选、孤儿缓存与可回收体积；只读。"""
        try:
            lib = self._media_lib()
            stats = lib.stats()
            missing = self.lib_missing_plan()
            cache = json.loads(self.media_cache_plan())
            roots = []
            groups = {}
            for row in lib.image_rows_for_duplicates():
                size = int(row.get("size") or 0)
                if size <= 0:
                    continue
                key = (size, int(row.get("width") or 0), int(row.get("height") or 0))
                groups.setdefault(key, []).append(row.get("path"))
            duplicates = [paths for paths in groups.values() if len(paths) > 1]
            for root in self._media_roots():
                roots.append({"id": media_library.root_id(root), "path": root})
            return {
                "ok": True,
                "stats": {"total": int(stats.get("total") or 0),
                          "missing": int(stats.get("missing") or 0),
                          "no_meta": int(stats.get("no_meta") or 0)},
                "missing": {"total": int(missing.get("total") or 0),
                            "stats": missing.get("stats") or {},
                            "truncated": bool(missing.get("truncated")),
                            "warnings": list(missing.get("warnings") or [])},
                "cache": cache,
                "duplicates": {"groups": len(duplicates),
                               "files": sum(len(paths) for paths in duplicates),
                               "paths": duplicates[:20]},
                "roots": roots,
                "reclaim_bytes": int((cache.get("totals") or {}).get("bytes") or 0),
                "warnings": list(dict.fromkeys(list(missing.get("warnings") or []) +
                                               list(cache.get("warnings") or []))),
            }
        except Exception as e:
            return {"ok": False, "msg": "媒体健康检查失败: %s" % str(e)[:200]}

    def media_health_relink(self, root_ids=None):
        """把旧根行的收藏/标签复制到当前根里的 1:1 全等新行；不删旧行。"""
        ids = list(root_ids or [])
        if not ids:
            ids = [media_library.root_id(root) for root in self._media_roots()]
        if not ids:
            return {"ok": False, "msg": "没有可用的资源库根目录"}
        try:
            moved = self._media_lib().relink_moved_roots(ids)
        except Exception as e:
            return {"ok": False, "msg": "批量重链失败: %s" % str(e)[:200]}
        return {"ok": True, "moved": int(moved or 0)}

    def media_health_cleanup(self, paths=None, confirm=False):
        """只回收当前媒体缓存计划里的孤儿海报；必须二次确认，统一走回收站。"""
        try:
            plan = json.loads(self.media_cache_plan())
            allowed = {str(item.get("path") or "") for item in
                       (plan.get("orphans") or {}).get("posters") or []}
            chosen = [str(path) for path in (paths or [])]
            bad = [path for path in chosen if path not in allowed]
            if bad:
                return {"ok": False, "msg": "只允许回收当前计划里的孤儿海报",
                        "rejected": bad[:20]}
            if not chosen:
                chosen = sorted(allowed)[:500]
            if not chosen:
                return {"ok": True, "need_confirm": False, "paths": [],
                        "msg": "没有可回收的孤儿海报"}
            return self.media_cache_recycle(chosen, bool(confirm))
        except Exception as e:
            return {"ok": False, "msg": "回收孤儿海报失败: %s" % str(e)[:200]}

    def lib_tags(self):
        return json.dumps(self._media_lib().list_tags() or [], ensure_ascii=False)

    def lib_tag_edit_preview(self, tag_id, name, color, parent_id=-1):
        """只读预览标签改名/改色/换父级的影响；不写标签表、不碰媒体。"""
        try:
            return self._media_lib().tag_edit_preview(tag_id, name, color, parent_id)
        except Exception as e:
            return {"ok": False, "msg": "预览标签变更失败: %s" % str(e)[:200]}

    def lib_tag_save(self, tag_id, name, color, parent_id=-1):
        # tag_id=0 新建 / parent_id=-1 无父：RPC 哨兵值原样透传给 A2 解释（§5.2）
        name = str(name or "").strip()
        if not name:
            return {"ok": False, "id": 0, "msg": "标签名不能为空"}
        try:
            tid = self._media_lib().save_tag(tag_id, name, str(color or ""), parent_id)
        except Exception as e:
            return {"ok": False, "id": 0, "msg": str(e)[:200]}
        return {"ok": bool(tid), "id": int(tid or 0), "msg": "" if tid else "保存失败"}

    def lib_tag_delete(self, tag_id):
        return {"ok": True, "removed": 1 if self._media_lib().delete_tag(tag_id) else 0}

    def lib_tag_health(self):
        """标签治理只读报告；不改标签表、不碰媒体。"""
        try:
            return self._media_lib().tag_health()
        except Exception as e:
            return {"ok": False, "msg": "标签治理检查失败: %s" % e, "groups": [], "unused": [],
                    "broken": [], "cycles": [], "totals": {}, "truncated": {}, "warnings": []}

    def lib_tag_merge(self, from_id, to_id, confirm=False):
        """把来源标签并入目标；confirm=False 只返回预览。"""
        try:
            from_id, to_id = int(from_id), int(to_id)
        except (TypeError, ValueError):
            return {"ok": False, "msg": "标签 id 无效", "merged": 0, "affected": 0}
        try:
            result = self._media_lib().tag_merge(from_id, to_id, dry_run=not bool(confirm))
        except Exception as e:
            return {"ok": False, "msg": "合并标签失败: %s" % e, "merged": 0, "affected": 0}
        if result.get("ok") and not confirm:
            result["need_confirm"] = True
            result["msg"] = "预览：%s；确认后才写入" % result.get("msg", "")
        return result

    def lib_tag_cleanup(self, ids_json, confirm=False):
        """删除未使用标签；confirm=False 只返回预览。"""
        ids, msg = self._lib_batch_ids(ids_json)
        if ids is None:
            return {"ok": False, "msg": msg, "purged": 0, "items": [], "rejected": []}
        try:
            result = self._media_lib().tag_cleanup(ids, dry_run=not bool(confirm))
        except Exception as e:
            return {"ok": False, "msg": "清理标签失败: %s" % e, "purged": 0,
                    "items": [], "rejected": []}
        if result.get("ok") and not confirm:
            result["need_confirm"] = True
            result["msg"] = "预览：将删除 %d 个未使用标签；确认后才写入" % int(result.get("purged") or 0)
        return result

    def _lib_db_busy_reason(self):
        """压缩前互斥：资源库或模型扫描都在全量读写磁盘/索引，不能让 VACUUM 插队。"""
        if getattr(self, "_lib_scan_st", {}).get("running"):
            return "资源库扫描进行中，拒绝压缩"
        if getattr(self, "mm_scan_state", {}).get("running"):
            return "模型扫描进行中，拒绝压缩"
        return ""

    def lib_db_health(self, deep=False):
        """资源库 SQLite 只读体检；不建库、不压缩。"""
        try:
            import library_db
            import media_library
            return library_db.health(media_library.db_path(), bool(deep))
        except Exception as e:
            return {"ok": False, "msg": "数据库体检失败: %s" % e, "exists": False,
                    "integrity": "unknown", "snapshot": None}

    def lib_db_vacuum(self, confirm=False):
        """快照优先的 VACUUM；confirm=False 只返回预览。"""
        try:
            import library_db
            import media_library
            path = media_library.db_path()
            busy = self._lib_db_busy_reason()
            if not confirm:
                preview = library_db.vacuum(path, confirm=False)
                try:
                    info = library_db.health(path)
                    preview["reclaimable_bytes"] = info.get("reclaimable_bytes", 0)
                    preview["snapshot_dir"] = os.path.dirname(path)
                    preview["latest_snapshot"] = info.get("snapshot")
                except Exception:
                    pass
                if busy:
                    preview["busy"] = busy
                return preview
            return library_db.vacuum(path, True, snapshot=True, busy_reason=busy)
        except Exception as e:
            return {"ok": False, "vacuumed": False, "msg": "压缩数据库失败: %s" % e,
                    "snapshot": None}

    def lib_delete(self, item_id):
        """删除只回收媒体文件本体、绝不连带 sidecar：ComfyUI 的同名 .json 被生成的图片和
        视频共享，删掉会毁掉另一件的元数据（rm_file 的连删语义在这里不适用）。"""
        item = self._media_lib().get_item(item_id)
        if not isinstance(item, dict):
            return {"ok": False, "msg": "条目不存在"}
        p = str(item.get("path") or "").strip()
        if not p or not os.path.isfile(p):
            return {"ok": False, "msg": "文件不存在"}
        try:
            if posix_compat.IS_WINDOWS:
                ok = _recycle_to_trash([p])
            else:
                ok = posix_compat.trash([p])
        except Exception as e:
            return {"ok": False, "msg": "删除失败: %s" % e}
        if not ok:
            return {"ok": False, "msg": "删除失败"}
        try:
            self._media_lib().mark_gone(item_id)
        except Exception:
            pass
        return {"ok": True, "msg": "已移入回收站"}

    def lib_autodetect_roots(self):
        """§6 候选顺序：安装目录 → 用户主目录 → 配置的 ComfyUI 根/模型目录 → 每个模型目录的父目录下 ComfyUI/output；取存在者、去重保序"""
        cands = [os.path.join(config.INSTALL_DIR, "ComfyUI", "output"),
                 os.path.join(os.path.expanduser("~"), "ComfyUI", "output")]
        root = str(self.cfg.get("comfyui_root") or "").strip()
        if root:
            cands.append(os.path.join(root, "output"))
        models_root = str(self.cfg.get("comfyui_models_root") or "").strip()
        if models_root:
            cands.append(os.path.join(os.path.dirname(os.path.normpath(models_root)), "output"))
        for d in (self.cfg.get("models_dirs") or []):
            try:
                if d:
                    cands.append(os.path.join(os.path.dirname(os.path.normpath(str(d))), "ComfyUI", "output"))
            except Exception:
                continue
        out, seen = [], set()
        for c in cands:
            try:
                k = os.path.normcase(os.path.realpath(c))
                if k not in seen and os.path.isdir(c):
                    seen.add(k)
                    out.append(c)
            except Exception:
                continue
        return {"ok": True, "roots": out}

    def _testrun_output_dir(self):
        """推导本机 ComfyUI 的 output 目录（用于把试跑结果纳入资源库）；找不到返回 ''。"""
        cfg = self.cfg or {}
        cands = []
        root = str(cfg.get("comfyui_root") or "").strip()
        if root:
            cands.append(os.path.join(root, "output"))
        models_root = str(cfg.get("comfyui_models_root") or "").strip()
        if models_root:
            cands.append(os.path.join(os.path.dirname(os.path.normpath(models_root)), "output"))
        for d in (cfg.get("models_dirs") or []):
            try:
                if d:
                    cands.append(os.path.join(os.path.dirname(os.path.normpath(str(d))), "output"))
            except Exception:
                continue
        for c in cands:
            if os.path.isdir(os.path.join(c, "cft_test")):
                return c
        for c in cands:
            if os.path.isdir(c):
                return c
        return ""

    @staticmethod
    def _testrun_db_path(output_dir):
        """插件试跑库（<ComfyUI>/user/cft-lora-picker/test_runs.db）；不存在返回 ''。"""
        comfy_root = os.path.dirname(os.path.normpath(str(output_dir or "")))
        path = os.path.join(comfy_root, "user", "cft-lora-picker", "test_runs.db")
        return path if os.path.isfile(path) else ""

    @staticmethod
    def _testrun_job_rows(db_path):
        """只读插件试跑库：返回 {(run_id, filename): {lora_name, prompt_key, mark, ...}}。"""
        if not db_path:
            return {}
        import sqlite3
        out = {}
        try:
            conn = sqlite3.connect("file:%s?mode=ro" % db_path.replace("\\", "/"), uri=True, timeout=5.0)
            conn.row_factory = sqlite3.Row
        except Exception:
            return {}
        try:
            rows = conn.execute(
                "SELECT j.run_id, j.lora_name, j.lora_key, j.prompt_key, j.seed, j.strength, "
                "j.filename, j.status, j.duration_ms, r.name AS run_name, r.template_id, "
                "m.mark AS mark FROM jobs j JOIN runs r ON r.id = j.run_id "
                "LEFT JOIN marks m ON m.run_id = j.run_id AND m.lora_key = j.lora_key "
                "WHERE j.status = 'done' AND j.filename <> ''").fetchall()
            for row in rows:
                item = dict(row)
                out[(str(item.get("run_id") or ""), str(item.get("filename") or ""))] = item
        except Exception:
            out = {}
        finally:
            try:
                conn.close()
            except Exception:
                pass
        return out

    def lib_import_testrun(self, run_id=""):
        """把批量试跑结果（output/cft_test/<run_id>/）纳入资源库。

        必要时把 output/cft_test 加进 media_roots（只新增、不动其它目录），增量扫描后
        按插件试跑库给结果图打「试跑 / 真实版 / 卡通版 / 保留·淘汰·待定」标签。"""
        output_dir = self._testrun_output_dir()
        if not output_dir:
            return json.dumps({"ok": False, "msg": "找不到 ComfyUI 输出目录（请在设置里填写 ComfyUI 根目录或模型目录）"},
                              ensure_ascii=False)
        cft_dir = os.path.join(output_dir, "cft_test")
        if not os.path.isdir(cft_dir):
            return json.dumps({"ok": False, "msg": "还没有试跑结果（%s 不存在）" % cft_dir},
                              ensure_ascii=False)
        run_id = str(run_id or "").strip()
        target = os.path.join(cft_dir, run_id) if run_id else cft_dir
        if not os.path.isdir(target):
            return json.dumps({"ok": False, "msg": "试跑批次不存在：%s" % run_id}, ensure_ascii=False)
        norm = lambda value: os.path.normcase(os.path.abspath(str(value)))
        roots = list(self._media_roots())
        root_keys = {norm(r) for r in roots}
        added_root = ""
        if norm(output_dir) in root_keys:
            scan_roots = [output_dir]
        elif norm(cft_dir) in root_keys:
            scan_roots = [cft_dir]
        else:
            roots.append(cft_dir)
            self.cfg["media_roots"] = roots
            if not config.save(self.cfg):
                return json.dumps({"ok": False, "msg": "保存资源库目录失败"}, ensure_ascii=False)
            added_root = cft_dir
            scan_roots = [cft_dir]
        exclude = self.cfg.get("media_exclude_dirs") or []
        try:
            res = self._media_lib().scan(scan_roots, exclude=exclude)
        except Exception as exc:
            return json.dumps({"ok": False, "msg": "扫描失败：%s" % str(exc)[:160]}, ensure_ascii=False)
        res = res if isinstance(res, dict) else {}
        self._lib_last_scan_at = time.time()
        lib = self._media_lib()
        jobs = self._testrun_job_rows(self._testrun_db_path(output_dir))
        tag_ids = {}

        def tag_id(name, color=""):
            if name not in tag_ids:
                try:
                    tag_ids[name] = int(lib.save_tag(0, name, color, None) or 0)
                except Exception:
                    tag_ids[name] = 0
            return tag_ids[name]

        imported = with_meta = with_loras = tagged = 0
        for root, _dirs, files in os.walk(target):
            for name in files:
                ext = os.path.splitext(name)[1].lower()
                if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".mov", ".webm", ".mkv"):
                    continue
                fp = os.path.join(root, name)
                item = lib.get_item_by_path(fp)
                if not item:
                    continue
                imported += 1
                if item.get("has_meta"):
                    with_meta += 1
                if item.get("loras"):
                    with_loras += 1
                rel = os.path.relpath(fp, cft_dir).replace("\\", "/")
                parts = rel.split("/")
                job = jobs.get((parts[0], parts[-1])) if len(parts) >= 2 else None
                names = ["试跑"]
                if job:
                    if job.get("prompt_key") == "real":
                        names.append("试跑·真实版")
                    elif job.get("prompt_key") == "cartoon":
                        names.append("试跑·卡通版")
                    mark = str(job.get("mark") or "").strip().lower()
                    if mark == "keep":
                        names.append("试跑·保留")
                    elif mark == "drop":
                        names.append("试跑·淘汰")
                    elif mark == "maybe":
                        names.append("试跑·待定")
                ids = [tag_id(n) for n in names]
                ids = [i for i in ids if i]
                if ids:
                    try:
                        lib.add_tags([item["id"]], ids)
                        tagged += 1
                    except Exception:
                        pass
        msg = "试跑结果已入库：%d 张（带元数据 %d，含 LoRA %d）" % (imported, with_meta, with_loras)
        if added_root:
            msg += "；已把 %s 加入资源库扫描目录" % added_root
        return json.dumps({"ok": True, "msg": msg, "dir": cft_dir, "added_root": added_root,
                           "imported": imported, "with_meta": with_meta, "with_loras": with_loras,
                           "tagged": tagged, "scan": {"added": int(res.get("added") or 0),
                                                      "updated": int(res.get("updated") or 0),
                                                      "total": int(res.get("total") or 0)}},
                          ensure_ascii=False)
