"""示例媒体（示例图与视频原片）在模型窝里的命名与归属规则 —— 唯一事实源。

形状变更（2026-10-29 用户决策）：以前落在 `<主干>.images/` 子目录里，现在**直接躺在窝里**，
与权重、`.civitai.info`、`.json`、`_评论.txt` 同级：

    <窝>/<主干>.safetensors
    <窝>/<主干>_image_01.jpg     ← 原 <窝>/<主干>.images/image_01.jpg
    <窝>/<主干>_video_01.mp4     ← 原 <窝>/<主干>.images/video_01.mp4

为什么必须带 `<主干>_` 前缀：`model_manager._SIDE_EXTS` 把全部图片扩展名都算附属扩展名，
裸名 `image_01.jpg` 落进窝里之后**无法归属到某个权重**，一窝多版本时必然互抢；前缀就是归属。

序号语义一字未改：`image_NN` ↔ `video_NN` 同序号仍然是「这张静图就是那条视频的首帧」的唯一
依据（详情/瀑布流/补帧/抓帧回传四条链路共用，见 docs/media-gallery-contract.md §0）。
本模块只搬位置与前缀，不动序号。
"""

import os
import re

IMAGE = "image"
VIDEO = "video"
_KINDS = (IMAGE, VIDEO)

# 尾部锚定 + 贪婪 stem：`foo_image_01_image_02.jpg` 的归属是 stem=`foo_image_01`、kind=image、
# idx=02。反过来（非贪婪）会把别人的帧认成 `foo` 的 01 号帧。
_FRAME_RE = re.compile(r"^(?P<stem>.+)_(?P<kind>image|video)_(?P<idx>\d{2,})$", re.I)

LEGACY_DIR_SUFFIX = ".images"
"""历史形状：`<主干>.images/` 目录。写入侧不再产出，读取侧与搬家工具必须继续认它，
因为存量库里它真实存在（本次改动自带一次搬家，但搬家失败/未搬的目录不能变成"看不见"）。"""

IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp")
VIDEO_EXTS = (".mp4", ".webm", ".mov", ".mkv", ".avi")


def stem_of(model_path):
    """权重路径 → 归属主干（文件名去扩展名）。空路径回 ''。"""
    if not model_path:
        return ""
    return os.path.splitext(os.path.basename(str(model_path)))[0]


def frame_name(stem, kind, idx, ext=""):
    """主干 + 种类 + 序号（1 基）→ 文件名。`%02d` 补零与历史完全一致，不改序号语义。"""
    kind = (kind or IMAGE).lower()
    if kind not in _KINDS:
        raise ValueError("kind 只能是 image/video，收到 %r" % (kind,))
    return "%s_%s_%02d%s" % (stem, kind, max(1, int(idx)), ext or "")


def frame_path(model_path, kind, idx, ext=""):
    """权重路径 → 帧的绝对落点（就在权重同目录，不建子目录）。"""
    p = str(model_path or "")
    return os.path.join(os.path.dirname(os.path.abspath(p)) or ".",
                        frame_name(stem_of(p), kind, idx, ext))


def parse(name):
    """文件名 → (主干, kind, 序号 1 基)；不是示例帧就返回 None。

    只认文件名，不碰磁盘：调用方可能拿的是绝对路径，这里统一取 basename。"""
    base = os.path.basename(str(name or ""))
    head = os.path.splitext(base)[0]
    m = _FRAME_RE.match(head)
    if not m:
        return None
    return m.group("stem"), m.group("kind").lower(), int(m.group("idx"))


def frame_index(name, stem=None):
    r"""文件名 → info images[] 的 0 基序号；认不出返回 -1。

    取代历史上三份各写一遍的 `image_(\d+)[.]`（`webui._frame_slot` 是左锚定 `re.match`，
    加了主干前缀就会全部失配 —— 那正是本次改动最容易静默漏掉的一处）。
    给了 `stem` 就同时校验归属：不是这个权重的帧一律 -1。"""
    got = parse(name)
    if not got:
        return -1
    f_stem, _kind, idx = got
    if stem is not None and f_stem != stem:
        return -1
    return idx - 1


def is_frame_of(name, stem):
    """这张图/视频是不是 `<stem>` 这个权重的示例帧（主干必须逐字相等）。"""
    got = parse(name)
    return bool(got and stem and got[0] == stem)


def kind_of(name):
    """帧文件名 → 'image' / 'video'；不是帧返回 ''。"""
    got = parse(name)
    return got[1] if got else ""


def legacy_dir_for(model_path):
    """历史子目录路径（`<主干>.images`）。读取侧与搬家工具用，写入侧不得再建。"""
    return os.path.splitext(str(model_path or ""))[0] + LEGACY_DIR_SUFFIX


def is_legacy_images_dir(name):
    """目录名是不是历史的 `<主干>.images`（全盘扫描的跳目录规则用它）。"""
    return str(name or "").casefold().endswith(LEGACY_DIR_SUFFIX)


def legacy_frame_index(name):
    """历史子目录里的裸名（`image_01.jpg` / `video_01.mp4`）→ 0 基序号；认不出 -1。

    存量搬家没跑完之前，读侧必须同时认新旧两种形状，否则「图在盘上但详情里看不见」
    会比原来的问题更糟。"""
    base = os.path.basename(str(name or ""))
    head = os.path.splitext(base)[0]
    m = re.match(r"^(?P<kind>image|video)_(?P<idx>\d{2,})$", head, re.I)
    if not m:
        return -1
    return int(m.group("idx")) - 1


def collect(model_path, kinds=_KINDS, include_legacy=True):
    """列出某个权重现有的示例帧：[(绝对路径, kind, 序号0基)]，按 (kind, 序号) 排序。

    新形状（窝内带主干前缀）与历史形状（`<主干>.images/` 裸名）一起收，**新形状优先**：
    同一序号两边都有时只回新形状那一条，避免同一帧在详情里出两次。
    重解析点（junction/symlink）一律不跟随 —— 历史事故就是有人把 `.images` 做成指向别处的
    junction，realpath 的「同层」校验照样通过，写盘写到模型目录之外。"""
    p = str(model_path or "")
    stem = stem_of(p)
    folder = os.path.dirname(os.path.abspath(p)) or "."
    found = {}
    try:
        entries = os.listdir(folder)
    except OSError:
        entries = []
    for fn in entries:
        full = os.path.join(folder, fn)
        named = is_frame_of(fn, stem) or str(fn).startswith(
            tuple(stem + "_" + k + "_" for k in _KINDS))
        if kinds and not named:
            continue
        if _is_reparse(full):
            continue
        k = kind_of(fn) or _kind_by_ext(fn)
        if k not in kinds:
            continue
        idx = frame_index(fn, stem)
        if idx < 0:
            # 带主干前缀但没有序号的（在线取封面落的 `<主干>_image_cover.png`）：按定义仍属于这个
            # 权重，旧实现里它以 `image_cover.png` 的身份住在 `.images/` 里是能被看见的，只认带序号
            # 的名字会让这类图凭空消失。排到最后，不参与序号配对。
            found.setdefault((k, 10 ** 6 + len(found)), full)
            continue
        found[(k, idx)] = full
    if include_legacy:
        ldir = legacy_dir_for(p)
        if os.path.isdir(ldir) and not _is_reparse(ldir):
            for fn in _safe_listdir(ldir):
                k = kind_of(fn) or _kind_by_ext(fn)
                if k not in kinds:
                    continue
                idx = legacy_frame_index(fn)
                full = os.path.join(ldir, fn)
                if _is_reparse(full):
                    continue
                if idx < 0:
                    # 老目录里手工丢进去的非 `image_NN` 命名图片：整个目录按定义就属于这个权重，
                    # 所以仍然算它的帧，只是没有序号可对 → 排到最后，别把它当成「不存在」。
                    # 旧实现是「列目录 + 按扩展名过滤」，直接丢掉它会让这些图在详情里凭空消失。
                    found.setdefault((k, 10 ** 6 + len(found)), full)
                    continue
                found.setdefault((k, idx), full)
    return sorted(([v, k, i if i < 10 ** 6 else -1] for (k, i), v in found.items()),
                  key=lambda r: (r[1], r[2] if r[2] >= 0 else 10 ** 6))


def _safe_listdir(d):
    try:
        return os.listdir(d)
    except OSError:
        return []


def _kind_by_ext(name):
    return VIDEO if os.path.splitext(str(name or ""))[1].lower() in VIDEO_EXTS else IMAGE


def is_reparse(path):
    """路径是不是重解析点（junction / symlink）。公开入口，别再 getattr 借私有函数。

    `os.path.islink` 对 Windows junction 返回 False，所以真正管用的是
    `FILE_ATTRIBUTE_REPARSE_POINT` 这一支。"""
    return _is_reparse(path)


def _is_reparse(path):
    try:
        if os.path.islink(path):
            return True
    except OSError:
        return True
    try:
        import ctypes
        import stat as _stat
        st = os.stat(path, follow_symlinks=False)
        if not bool(st.st_file_attributes & _stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return False
        # 只认 junction / symlink：外壳建的普通缩略点不是攻击面，但为稳妥仍一并拒绝
        return True
    except (OSError, AttributeError, ImportError):
        return False
