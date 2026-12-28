# -*- coding: utf-8 -*-
"""参考图库数据层：sqlite 索引 + 三级目录落盘 + sidecar + 缩略图缓存。

契约出处：「参考图库 v1」冻结契约（webui / browser_bridge / 扩展 / AI 四方共用，改形状要走契约流程）。
本文件只管「数据」：HTTP 编排在 webui.Api.reference_*，桥分发在 browser_bridge._reference。
物理目录（三级分桶防单目录过大，用户定案）：

    <reference_dir>/<集合名>/<底模家族>/<YYYY-MM>/<imageId>_<短标题>.<ext>   （原图）
    同名 .json sidecar

sqlite（reference_images.db，在 APP_DIR）建表风格参照 media_library.py：DDL 只在本模块，
一次操作一条短连接，user_version 与 meta.schema_version 同步登记。
sanitize / ratio / parse_ref / sidecar / 短标题都写成模块级纯函数，方便单测。
"""
import contextlib
import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
import urllib.parse

import config

DB_NAME = "reference_images.db"
SCHEMA_VERSION = 1
UNFILED_COLLECTION = "未分类"       # 未提供集合名时的默认落点
UNTAGGED_BASE = "未标注"            # API baseModel 缺失/为空时的目录名
NO_META_TITLE = "image"             # 无 meta 时文件名短标题兜底
THUMB_DIR_NAME = ".thumbs"
NAME_MAX = 80                       # 目录/文件名每段总长上限（契约）
TITLE_MAX = 40                      # 短标题截断长度（契约）
PROMPT_SNIPPET_MAX = 200            # items 端点 prompt 截断（契约）
PAGE_SIZE_DEFAULT = 100             # items 端点 page_size 默认（契约）
PAGE_SIZE_MAX = 500                 # items 端点 page_size 硬上限
THUMB_SIZE_MIN, THUMB_SIZE_MAX, THUMB_SIZE_DEFAULT = 64, 1024, 512
THUMB_CACHE_MAX_BYTES = 300 * 1024 * 1024   # .thumbs 容量上限（v1.1 契约）：超限按 mtime 清最旧
# 「算 NSFW」的门槛：civitai nsfwLevel 位值口径（PG=1 / PG13=2 / R=4 / X=8 / XX=16，
# 与 civitai_api.BROWSING_LEVEL_ALL 的位一致）。hide 只挡 R 及以上，PG/PG13 不算 NSFW。
NSFW_LEVEL_MIN = 4
COMMON_RATIOS = ((2, 3), (3, 2), (1, 1), (4, 3), (3, 4), (16, 9), (9, 16), (21, 9), (4, 5), (5, 4))
RATIO_SNAP_TOLERANCE = 0.03         # gcd 约分不中时，比例偏差 ≤3% 视作「贴近」常见比例（如 1344x768→16:9）

_SCHEMA_SQL = (
    """CREATE TABLE IF NOT EXISTS items(
  image_id      INTEGER PRIMARY KEY,
  path          TEXT UNIQUE,
  filename      TEXT,
  collection_id INTEGER,
  base_model    TEXT,
  checkpoint    TEXT,
  loras_json    TEXT,
  prompt        TEXT,
  negative      TEXT,
  search_text   TEXT,
  width         INTEGER,
  height        INTEGER,
  ratio         TEXT,
  seed          TEXT,
  steps         INTEGER,
  cfg           REAL,
  sampler       TEXT,
  username      TEXT,
  post_id       INTEGER,
  source_url    TEXT,
  nsfw          INTEGER,
  created_at    TEXT,
  saved_at      TEXT,
  starred       INTEGER DEFAULT 0,
  has_meta      INTEGER,
  extra_json    TEXT
)""",
    "CREATE INDEX IF NOT EXISTS ix_ref_items_collection ON items(collection_id)",
    "CREATE INDEX IF NOT EXISTS ix_ref_items_base ON items(base_model)",
    "CREATE INDEX IF NOT EXISTS ix_ref_items_ratio ON items(ratio)",
    "CREATE INDEX IF NOT EXISTS ix_ref_items_star ON items(starred)",
    "CREATE INDEX IF NOT EXISTS ix_ref_items_saved ON items(saved_at)",
    """CREATE TABLE IF NOT EXISTS collections(
  id         INTEGER PRIMARY KEY,
  name       TEXT UNIQUE,
  created_at TEXT
)""",
    "CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)",
)

# items 端点排序白名单：任何用户输入只能命中这里的键，绝不拼接原始字符串（media_library.SORT_SQL 同款纪律）
SORT_SQL = {
    "saved": "i.saved_at DESC, i.image_id DESC",
    "created": "i.created_at DESC, i.image_id DESC",
}

_ILLEGAL_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
# Windows 保留设备名：目录叫 NUL/COM1 这类名字会被系统吞掉（config._RESERVED_NAMES 同口径；
# 这里独立一份，不跨模块读别人家的私有符号）
_RESERVED_NAMES = frozenset(("con", "prn", "aux", "nul") +
                            tuple("com%d" % i for i in range(1, 10)) +
                            tuple("lpt%d" % i for i in range(1, 10)))
# /images/<id> 形态只认 C 站域名（契约）；?imageId= 形态不限域名
_IMAGE_URL_HOSTS = frozenset(("civitai.com", "www.civitai.com", "civitai.red", "www.civitai.red"))


# ------------------------------------------------------------------ 纯函数：sanitize / 名称
def sanitize_name(value, fallback=""):
    """目录/文件名一段的 sanitize（Windows 语义，契约）：

    · 非法字符 \\ / : * ? " < > | 与控制字符替换为 _
    · 剥首尾空白与结尾的点/空格（Windows 会静默裁掉，等于悄悄改落点）
    · 保留设备名（CON/NUL/COM1…）裸名加 _ 前缀
    · 总长 ≤ NAME_MAX；截断可能正好停在点上，截完再剥一次
    · 整段只剩 _ （原文全是非法字符，如 "///"）与清洗后为空（含纯点段）同样返回 fallback，
      由调用方给「未分类/image」这类兜底——全是下划线的目录名不是用户想要的
    """
    text = _ILLEGAL_CHARS.sub("_", str(value or ""))
    text = text.strip().rstrip(". ")
    if not text or not set(text) - {"_"}:
        return fallback
    if "." not in text and text.lower() in _RESERVED_NAMES:
        text = "_" + text
    if len(text) > NAME_MAX:
        text = text[:NAME_MAX].rstrip(". ")
    return text or fallback


def short_title(prompt):
    """prompt 前 TITLE_MAX 字符（词边界回退）sanitize；空/全被清掉 → "image"。"""
    text = " ".join(str(prompt or "").split())
    if not text:
        return NO_META_TITLE
    if len(text) > TITLE_MAX:
        text = text[:TITLE_MAX]
        for sep in (" ", ",", "，", "、", "_", "-"):
            idx = text.rfind(sep)
            if idx >= TITLE_MAX // 2:      # 回退只到半程，避免极端长词把标题削没了
                text = text[:idx]
                break
    return sanitize_name(text, NO_META_TITLE) or NO_META_TITLE


def ext_for_url(url):
    """原图直链 → 扩展名；webp/png 优先，其余一律 .jpg（_images_fill_targets 同款兜底）。"""
    head = str(url or "").lower().split("?", 1)[0]
    for ext in (".webp", ".png", ".jpeg", ".gif", ".jpg"):
        if ext in head:
            return ".jpg" if ext == ".jpeg" else ext
    return ".jpg"


# ------------------------------------------------------------------ 纯函数：imageId 解析
def parse_image_ref(ref):
    """imageId 三种合法形态（冻结契约）：纯数字 / civitai.red|civitai.com 的 /images/<id> /
    任意带 ?imageId=<id> 的链接；解析失败返回 None（HTTP 层据此回 reason:"bad_ref"）。

    ?imageId= 优先于 /images/（两个都给时用户写哪个算哪个）；"0" 不算合法 id。
    """
    text = str(ref or "").strip()
    if not text:
        return None
    if text.isdigit():
        return int(text) or None
    if "://" not in text:
        text = "https://" + text          # 用户常粘成 civitai.com/images/1，补 scheme 再解析
    try:
        parts = urllib.parse.urlsplit(text)
        query = urllib.parse.parse_qs(parts.query)
    except ValueError:
        return None
    qid = (query.get("imageId") or [""])[0].strip()
    if qid.isdigit() and int(qid):
        return int(qid)
    host = (parts.netloc or "").rsplit("@", 1)[-1].split(":", 1)[0].lower()
    if host in _IMAGE_URL_HOSTS:
        seg = [s for s in parts.path.split("/") if s]
        if len(seg) == 2 and seg[0] == "images" and seg[1].isdigit() and int(seg[1]):
            return int(seg[1])
    return None


# ------------------------------------------------------------------ 纯函数：NSFW / 生成参数判定
_NSFW_LEVEL_BITS = {
    "none": 1, "pg": 1, "soft": 2, "pg13": 2,
    "mature": 4, "r": 4, "x": 8, "xx": 16, "xxx": 16,
}
_GEN_META_KEYS = ("prompt", "negativePrompt", "Model", "seed", "steps", "cfgScale",
                  "sampler", "scheduler", "resources", "comfy", "workflow", "Size",
                  "VAE", "Clip skip", "Denoising strength", "Hires upscale")


def nsfw_bits(item):
    """C 站 item 的 NSFW 位值：优先 browsingLevel（int），其次 nsfwLevel（int 或字符串）。

    实测 /api/v1/images 的 nsfwLevel 是 "None"/"Soft"/"Mature"/"X" 字符串，
    旧实现直接塞进 INTEGER 列会被 _db_int 吞成 0，导致 nsfw=hide 永远挡不住。
    """
    if not isinstance(item, dict):
        return 0
    for key in ("browsingLevel", "nsfwLevel"):
        value = item.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    text = str(item.get("nsfwLevel") or "").strip().lower()
    return _NSFW_LEVEL_BITS.get(text, 0)


def has_generation_meta(item):
    """item.meta 里是否有可用的生成参数（prompt/Model/seed/...）；None/空 dict 不算。"""
    gen = item.get("meta") if isinstance(item, dict) else None
    if not isinstance(gen, dict) or not gen:
        return False
    for key in _GEN_META_KEYS:
        value = gen.get(key)
        if value not in (None, "", [], {}):
            return True
    return False


# ------------------------------------------------------------------ 纯函数：localPath 分支幂等键
LOCAL_ID_BASE = 9_000_000_000_000_000    # localPath 派生 id 段起点（16 位、9 开头）
LOCAL_ID_SPAN = 1_000_000_000_000_000    # 段宽 1e15：sha1 64bit 取模后落 [9e15, 1e16)


def local_id_for_path(path, mtime=None, size=None):
    """localPath 分支（P3）的 image_id 幂等键：sha1(normcase(绝对路径)+mtime+size) → 正整数。

    为什么映射进 9e15 起的固定段：C 站 imageId 现量级 ≤11 位且只增，9e15 段与真实 id 空间
    不相交——localPath 的行永远不会顶掉 imageId 分支的登记（register 同主键 = already）。
    同一路径 + 修改时间 + 大小必得同一 id（重复保存 → already:true）；文件被重新生成
    （mtime/size 变化）则视为新图。文件 stat 不到（不存在/盘符失效）返回 None，由调用方回
    reason:"bad_local_path"。
    """
    try:
        ap = os.path.normcase(os.path.abspath(path))
        if mtime is None or size is None:
            st = os.stat(ap)
            mtime, size = st.st_mtime, st.st_size
    except OSError:
        return None
    digest = hashlib.sha1(("%s|%r|%d" % (ap, float(mtime), int(size))).encode("utf-8", "ignore"))
    return LOCAL_ID_BASE + (int(digest.hexdigest()[:16], 16) % LOCAL_ID_SPAN)


# ------------------------------------------------------------------ 纯函数：比例
def ratio_of(width, height):
    """gcd 约分后先精确命中常见比例表，再按 ≤3% 偏差「贴近」；都中不上写 "WxH"（原始尺寸）。"""
    try:
        w, h = int(width), int(height)
    except (TypeError, ValueError):
        return ""
    if w <= 0 or h <= 0:
        return ""
    g = math.gcd(w, h)
    rw, rh = w // g, h // g
    for tw, th in COMMON_RATIOS:
        if (rw, rh) == (tw, th):
            return "%d:%d" % (tw, th)
    value = rw / rh
    for tw, th in COMMON_RATIOS:
        if abs(value - tw / th) / (tw / th) <= RATIO_SNAP_TOLERANCE:
            return "%d:%d" % (tw, th)
    return "%dx%d" % (w, h)


# ------------------------------------------------------------------ 纯函数：落盘路径
def rel_path_for(collection_name, base_family, saved, image_id, title, ext):
    """三级目录 + 文件名（相对 reference_dir）。

    saved 接受 struct_time 或 datetime（都看年月）；每段过 sanitize，兜底「未分类/未标注/image」。
    """
    if hasattr(saved, "tm_year"):
        month = "%04d-%02d" % (saved.tm_year, saved.tm_mon)
    else:
        month = "%04d-%02d" % (saved.year, saved.month)
    return os.path.join(
        sanitize_name(collection_name, UNFILED_COLLECTION) or UNFILED_COLLECTION,
        sanitize_name(base_family, UNTAGGED_BASE) or UNTAGGED_BASE,
        month,
        "%d_%s%s" % (image_id, sanitize_name(title, NO_META_TITLE) or NO_META_TITLE,
                     ext or ".jpg"))


def now_stamp(ts=None):
    """本地时间字符串（saved_at 列与 sidecar.savedAt 用同一份，保证两边对得上）。"""
    return time.strftime("%Y-%m-%d %H:%M:%S",
                         time.localtime(time.time() if ts is None else ts))


# ------------------------------------------------------------------ 纯函数：sidecar / 参数
def build_sidecar(meta, image_id, url, collection_name, saved_at):
    """契约字段逐一落位：缺的字段写 null；meta 原样整体放进 meta 键（绝不编造参数）。"""
    m = meta if isinstance(meta, dict) else {}
    return {
        "version": 1,
        "imageId": image_id,
        "url": url or None,
        "postId": m.get("postId"),
        "modelVersionIds": m.get("modelVersionIds"),
        "baseModel": m.get("baseModel") or None,
        "username": m.get("username"),
        "nsfwLevel": m.get("nsfwLevel"),
        "width": m.get("width"),
        "height": m.get("height"),
        "hash": m.get("hash"),
        "stats": m.get("stats"),
        "tags": m.get("tags"),
        "meta": m or None,
        "collection": collection_name,
        "savedAt": saved_at,
    }


def write_sidecar(sidecar_path, data):
    """sidecar JSON：UTF-8、2 空格缩进、LF 换行、ensure_ascii=False（中文 prompt 保持可读）。

    newline 显式给 LF：Windows 文本模式默认 CRLF，会让同一份 sidecar 在两个平台字节不同。"""
    with open(sidecar_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def update_sidecar_collection(sidecar_path, collection_name):
    """换集合/改名后同步 sidecar.collection；sidecar 丢了不阻塞主流程（索引仍是真源）。"""
    try:
        with open(sidecar_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("collection") != collection_name:
            data["collection"] = collection_name
            write_sidecar(sidecar_path, data)
    except (OSError, ValueError):
        pass


def extract_params(meta):
    """生成参数回收（sqlite 索引列）：checkpoint=meta["Model"]、loras=meta.resources 的 LORA 资源。

    C 站 item 的 meta 键才是生成参数对象（baseModel/username 在 item 外层）；
    Model 字段偶尔是对象（带 name 子键），拍平成字符串。缺什么返回什么，绝不编造。
    """
    gen = (meta or {}).get("meta") if isinstance(meta, dict) else None
    gen = gen if isinstance(gen, dict) else {}
    model = gen.get("Model")
    if isinstance(model, dict):
        model = model.get("name") or model.get("full") or ""
    loras = []
    for res in gen.get("resources") or []:
        if not isinstance(res, dict) or str(res.get("type") or "").lower() != "lora":
            continue
        version = res.get("modelVersion") if isinstance(res.get("modelVersion"), dict) else {}
        loras.append({"name": str(res.get("model") or version.get("name") or "")[:200],
                      "hash": str(res.get("hash") or version.get("hash") or ""),
                      "weight": res.get("weight")})
    seed = gen.get("seed")
    return {
        "checkpoint": str(model or "").strip()[:200],
        "loras": loras,
        "prompt": str(gen.get("prompt") or ""),
        "negative": str(gen.get("negativePrompt") or ""),
        "seed": None if seed is None else str(seed),
        "steps": _db_int(gen.get("steps")),
        "cfg": _db_float(gen.get("cfgScale")),
        "sampler": str(gen.get("sampler") or "")[:200],
    }


def build_search_text(prompt, negative, checkpoint, lora_names, username, collection_name):
    """prompt+负面+底模+LoRA 名+作者+集合名 → 转小写空格连接（items 的 q= 全按它 LIKE）。"""
    parts = [prompt, negative, checkpoint]
    parts.extend(lora_names or [])
    parts.append(username)
    parts.append(collection_name)
    return " ".join(str(p) for p in parts if p).lower()


# ------------------------------------------------------------------ 小工具
def db_path():
    """每次现取 config.APP_DIR（测试 patch 目录靠这条，media_library.db_path 同款）。"""
    return os.path.join(config.APP_DIR, DB_NAME)


def reference_root(cfg=None):
    """参考图根目录：config.reference_dir；空 = <APP_DIR>/references（archive_root 同款回落）。"""
    text = str((cfg or {}).get("reference_dir") or "").strip() if isinstance(cfg, dict) else ""
    return text or os.path.join(config.APP_DIR, "references")


def _db_int(value):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _db_float(value):
    try:
        return float(value)
    except (TypeError, ValueError, OverflowError):
        return None


# ------------------------------------------------------------------ sqlite 索引
class ReferenceLibrary(object):
    """参考图索引：一次操作一条短连接（与 media_library.MediaLibrary 同款理由）。

    root 只管文件落盘（可随设置变化重建实例），库文件固定在 config.APP_DIR。
    """

    _INSERT_ITEM_SQL = """INSERT OR REPLACE INTO items(
      image_id, path, filename, collection_id, base_model, checkpoint, loras_json, prompt, negative,
      search_text, width, height, ratio, seed, steps, cfg, sampler, username, post_id, source_url,
      nsfw, created_at, saved_at, starred, has_meta, extra_json)
    VALUES(:image_id, :path, :filename, :collection_id, :base_model, :checkpoint, :loras_json,
      :prompt, :negative, :search_text, :width, :height, :ratio, :seed, :steps, :cfg, :sampler,
      :username, :post_id, :source_url, :nsfw, :created_at, :saved_at, :starred, :has_meta,
      :extra_json)"""

    _ITEM_SELECT = ("SELECT i.*, c.name AS collection_name FROM items i "
                    "LEFT JOIN collections c ON c.id = i.collection_id")

    def __init__(self, root=None, path=None):
        self.root = os.path.abspath(root) if root else reference_root(None)
        self.path = os.path.abspath(path) if path else db_path()
        self._ready = False
        with self._db():
            pass                          # 立即建表：首次查询不用等 DDL

    @contextlib.contextmanager
    def _db(self):
        directory = os.path.dirname(self.path)
        if directory and not os.path.isdir(directory):
            os.makedirs(directory, exist_ok=True)
        if self._ready and not os.path.exists(self.path):
            self._ready = False           # 库文件被外部清掉（数据迁移/测试）→ 重新建表
        with contextlib.closing(sqlite3.connect(self.path, timeout=15)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout=15000")
            conn.execute("PRAGMA journal_mode=WAL")
            try:
                self._ensure_schema(conn)
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def _ensure_schema(self, conn):
        if self._ready:
            return
        conn.executescript("PRAGMA user_version = %d;\n" % SCHEMA_VERSION +
                           ";\n".join(_SCHEMA_SQL) + ";")
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', ?)",
                     (str(SCHEMA_VERSION),))
        self._ready = True

    # ---------------------------------------------------------------- 登记 / 单条查询
    def register(self, payload):
        """登记一条参考图；loras 是 list，ratio / search_text / loras_json 在这里统一派生。

        同 image_id 已存在 → already:true（webui 下载前会先查一次，这里是并发兜底，不重复落盘）。
        """
        p = dict(payload or {})
        image_id = _db_int(p.get("image_id"))
        if image_id is None:
            return {"ok": False, "msg": "image_id 缺失"}
        with self._db() as conn:
            old = conn.execute("SELECT path FROM items WHERE image_id=?", (image_id,)).fetchone()
            if old is not None:
                return {"ok": True, "already": True, "path": old["path"]}
            name = self._collection_name(conn, p.get("collection_id"))
            loras = [l for l in (p.get("loras") or []) if isinstance(l, dict)]
            width, height = _db_int(p.get("width")), _db_int(p.get("height"))
            row = {
                "image_id": image_id,
                "path": str(p.get("path") or ""),
                "filename": os.path.basename(str(p.get("path") or "")),
                "collection_id": _db_int(p.get("collection_id")),
                "base_model": str(p.get("base_model") or "")[:200],
                "checkpoint": str(p.get("checkpoint") or "")[:200],
                "loras_json": json.dumps(loras, ensure_ascii=False),
                "prompt": str(p.get("prompt") or ""),
                "negative": str(p.get("negative") or ""),
                "search_text": build_search_text(
                    p.get("prompt"), p.get("negative"), p.get("checkpoint"),
                    [l.get("name") for l in loras if l.get("name")],
                    p.get("username"), name),
                "width": width, "height": height,
                "ratio": ratio_of(width, height),
                "seed": None if p.get("seed") is None else str(p.get("seed")),
                "steps": _db_int(p.get("steps")),
                "cfg": _db_float(p.get("cfg")),
                "sampler": str(p.get("sampler") or "")[:200],
                "username": str(p.get("username") or "")[:200],
                "post_id": _db_int(p.get("post_id")),
                "source_url": str(p.get("source_url") or "")[:1000],
                "nsfw": _db_int(p.get("nsfw")) or 0,
                "created_at": p.get("created_at") or None,
                "saved_at": p.get("saved_at") or now_stamp(),
                "starred": 1 if p.get("starred") else 0,
                "has_meta": 1 if p.get("has_meta") else 0,
                "extra_json": p.get("extra_json") if isinstance(p.get("extra_json"), str) else "{}",
            }
            conn.execute(self._INSERT_ITEM_SQL, row)
            return {"ok": True, "already": False, "path": row["path"]}

    def get(self, image_id):
        image_id = _db_int(image_id)
        if image_id is None:
            return None
        with self._db() as conn:
            row = conn.execute(self._ITEM_SELECT + " WHERE i.image_id=?",
                               (image_id,)).fetchone()
            return dict(row) if row is not None else None

    def check(self, image_id):
        """GET /api/reference/check 的数据面：{ok, saved, collection?}。"""
        row = self.get(image_id)
        if row is None:
            return {"ok": True, "saved": False}
        return {"ok": True, "saved": True, "collection": row.get("collection_name") or ""}

    def delete(self, image_id):
        """索引记录 + 文件（含 sidecar）一并删除；文件不在盘上时索引照样清（契约：删除是兜底操作）。"""
        image_id = _db_int(image_id)
        if image_id is None:
            return {"ok": False, "reason": "bad_ref"}
        with self._db() as conn:
            row = conn.execute("SELECT path FROM items WHERE image_id=?", (image_id,)).fetchone()
            if row is None:
                return {"ok": True, "gone": True}
            path = str(row["path"] or "")
            conn.execute("DELETE FROM items WHERE image_id=?", (image_id,))
        for target in (path, path + ".json"):
            try:
                if target and os.path.isfile(target):
                    os.unlink(target)
            except OSError:
                pass
        self._drop_thumb_cache(image_id)
        self._prune_empty_dirs(os.path.dirname(path))
        return {"ok": True}

    def set_star(self, image_id, starred):
        image_id = _db_int(image_id)
        if image_id is None:
            return {"ok": False, "msg": "image_id 不合法"}
        with self._db() as conn:
            cur = conn.execute("UPDATE items SET starred=? WHERE image_id=?",
                               (1 if starred else 0, image_id))
            if not cur.rowcount:
                return {"ok": False, "msg": "参考图不存在"}
            return {"ok": True, "starred": 1 if starred else 0}

    # ---------------------------------------------------------------- 列表 / 集合
    def items(self, collection="all", q="", base="", ratio="", starred=None, nsfw="show",
              sort="saved", page=1, page_size=100):
        """GET /api/reference/items 的数据面：全部筛选参数来自桥层字符串，这里逐个判形。

        q= 按 search_text 的 AND 包含（每词一个 LIKE，最多 8 词）；nsfw=hide 挡 R 及以上；
        排序只认 SORT_SQL 白名单。v1.1：行内补可选字段（有值才出现），顶层带 facets.base——
        只随 collection 收窄（all=全库），其余筛选参数一概不影响；base_model 缺失计进「未标注」。
        """
        page = max(1, _db_int(page) or 1)
        page_size = min(PAGE_SIZE_MAX, max(1, _db_int(page_size) or PAGE_SIZE_DEFAULT))
        coll_where, coll_params = [], []
        text = str(collection or "").strip()
        if text and text != "all":
            cid = _db_int(text)
            if cid is None:
                return {"ok": False, "msg": "collection 参数应为集合 id 或 all"}
            coll_where.append("i.collection_id=?")
            coll_params.append(cid)
        where, params = [], []
        for term in [t for t in str(q or "").lower().split() if t][:8]:
            escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where.append("i.search_text LIKE ? ESCAPE '\\'")
            params.append("%" + escaped + "%")
        if str(base or "").strip():
            where.append("i.base_model=?")
            params.append(str(base).strip())
        if str(ratio or "").strip():
            where.append("i.ratio=?")
            params.append(str(ratio).strip())
        if str(starred or "") == "1":
            # 只有 "1" 才筛星标；"0"/缺省＝不过滤（页面 ★复选框未勾选发 "0"，与
            # test_reference_page.cjs 的 mock 同一语义，否则默认视图丢失全部星标项）。
            where.append("i.starred=?")
            params.append(1)
        if str(nsfw or "show") == "hide":
            where.append("(i.nsfw IS NULL OR i.nsfw < ?)")
            params.append(NSFW_LEVEL_MIN)
        clause = (" WHERE " + " AND ".join(coll_where + where)) if (coll_where or where) else ""
        coll_clause = (" WHERE " + " AND ".join(coll_where)) if coll_where else ""
        order = SORT_SQL.get(str(sort or ""), SORT_SQL["saved"])
        with self._db() as conn:
            total = conn.execute("SELECT COUNT(*) FROM items i" + clause,
                                 coll_params + params).fetchone()[0]
            rows = conn.execute(self._ITEM_SELECT + clause + " ORDER BY " + order +
                                " LIMIT ? OFFSET ?",
                                coll_params + params + [page_size, (page - 1) * page_size]).fetchall()
            frows = conn.execute(
                "SELECT COALESCE(NULLIF(i.base_model,''), ?) AS fam, COUNT(*) AS n "
                "FROM items i" + coll_clause + " GROUP BY fam",
                [UNTAGGED_BASE] + coll_params).fetchall()   # 占位符顺序：COALESCE 在前
        facet = {"base": {r["fam"]: int(r["n"])
                          for r in sorted(frows, key=lambda x: (-int(x["n"]), x["fam"]))}}
        out = []
        for r in rows:
            row = {"image_id": int(r["image_id"]), "filename": r["filename"] or "",
                   "collection": r["collection_name"] or "", "base_model": r["base_model"] or "",
                   "ratio": r["ratio"] or "", "width": r["width"], "height": r["height"],
                   "starred": int(r["starred"] or 0), "has_meta": int(r["has_meta"] or 0),
                   "prompt": (r["prompt"] or "")[:PROMPT_SNIPPET_MAX],
                   "saved_at": r["saved_at"]}
            # v1.1 可选字段：有值才输出（无 meta 行没有这些键，前端按「字段存在」条件渲染）
            if r["negative"]:
                row["negative"] = r["negative"]
            if r["sampler"]:
                row["sampler"] = r["sampler"]
            if r["steps"] is not None:
                row["steps"] = int(r["steps"])
            if r["cfg"] is not None:
                row["cfg"] = _db_float(r["cfg"])
            if r["seed"] not in (None, ""):
                row["seed"] = str(r["seed"])
            if r["username"]:
                row["username"] = r["username"]
            if r["path"]:
                row["path"] = r["path"]
            try:
                loras = json.loads(r["loras_json"] or "[]")
            except ValueError:
                loras = []            # 手改库损坏的 loras_json 不该拖垮整个列表页
            if loras:
                row["loras"] = loras
            out.append(row)
        return {"ok": True, "total": int(total), "page": page,
                "page_size": page_size, "items": out, "facets": facet}

    def collections(self):
        with self._db() as conn:
            rows = conn.execute(
                """SELECT c.id, c.name, COUNT(i.image_id) AS count FROM collections c
                   LEFT JOIN items i ON i.collection_id = c.id
                   GROUP BY c.id ORDER BY c.id""").fetchall()
        return [{"id": int(r["id"]), "name": r["name"], "count": int(r["count"] or 0)}
                for r in rows]

    def ensure_collection(self, name):
        """按名取集合 id，没有就建（save 流程用；名过 sanitize，兜底「未分类」）。

        并发 save（同集合多行同时进）会在 INSERT 上撞 UNIQUE：失败后重查一次，
        先插入者建的同一行就是本行要的 id——绝不让 sqlite 原始报错打断整次 save。"""
        clean = sanitize_name(name, UNFILED_COLLECTION) or UNFILED_COLLECTION
        with self._db() as conn:
            row = conn.execute("SELECT id FROM collections WHERE name=?", (clean,)).fetchone()
            if row is not None:
                return {"ok": True, "id": int(row["id"]), "created": False, "name": clean}
            try:
                cur = conn.execute("INSERT INTO collections(name, created_at) VALUES(?, ?)",
                                   (clean, now_stamp()))
            except sqlite3.IntegrityError:
                row = conn.execute("SELECT id FROM collections WHERE name=?",
                                   (clean,)).fetchone()
                if row is not None:
                    return {"ok": True, "id": int(row["id"]), "created": False, "name": clean}
                raise
            return {"ok": True, "id": int(cur.lastrowid), "created": True, "name": clean}

    def collection_create(self, name):
        clean = sanitize_name(name, "")
        if not clean:
            return {"ok": False, "msg": "集合名不能为空（或全是非法字符）"}
        with self._db() as conn:
            exists = conn.execute("SELECT id FROM collections WHERE name=?", (clean,)).fetchone()
            if exists is not None:
                return {"ok": False, "msg": "同名集合已存在"}
            cur = conn.execute("INSERT INTO collections(name, created_at) VALUES(?, ?)",
                               (clean, now_stamp()))
            return {"ok": True, "id": int(cur.lastrowid)}

    def collection_delete(self, collection_id):
        """仅空集合可删（契约）；集合不存在也算失败，避免把「删了」误报成功。"""
        cid = _db_int(collection_id)
        if cid is None:
            return {"ok": False, "msg": "id 不合法"}
        with self._db() as conn:
            count = conn.execute("SELECT COUNT(*) FROM items WHERE collection_id=?",
                                 (cid,)).fetchone()[0]
            if count:
                return {"ok": False, "msg": "集合内还有 %d 张参考图，先清空再删" % int(count)}
            cur = conn.execute("DELETE FROM collections WHERE id=?", (cid,))
            if not cur.rowcount:
                return {"ok": False, "msg": "集合不存在"}
            return {"ok": True, "id": cid}

    def collection_rename(self, collection_id, new_name):
        """改名 + 物理搬目录：每个文件挪到 <新集合>/<原底模>/<原年月>/ 下，索引 path 同步，
        sidecar.collection 重写。搬不动的文件保留原 path（索引跟盘上事实走），错误逐条上报。"""
        cid = _db_int(collection_id)
        if cid is None:
            return {"ok": False, "msg": "id 不合法"}
        clean = sanitize_name(new_name, "")
        if not clean:
            return {"ok": False, "msg": "新名字不能为空（或全是非法字符）"}
        with self._db() as conn:
            row = conn.execute("SELECT id, name FROM collections WHERE id=?", (cid,)).fetchone()
            if row is None:
                return {"ok": False, "msg": "集合不存在"}
            if row["name"] == clean:
                return {"ok": True, "id": cid, "name": clean, "moved": 0, "unchanged": True}
            dup = conn.execute("SELECT id FROM collections WHERE name=?", (clean,)).fetchone()
            if dup is not None:
                return {"ok": False, "msg": "同名集合已存在"}
            moved, errors = 0, []
            for item in conn.execute("SELECT image_id, path, filename FROM items "
                                     "WHERE collection_id=?", (cid,)).fetchall():
                item = dict(item)
                new_abs = os.path.join(self.root, self._new_rel_for_collection(item, clean))
                old_abs = os.path.abspath(str(item["path"] or ""))
                if os.path.normcase(old_abs) == os.path.normcase(os.path.abspath(new_abs)):
                    continue
                moved_ok, error = self._move_files(item["path"], new_abs)
                if not moved_ok:
                    errors.append("%s: %s" % (item.get("filename") or item["image_id"], error))
                    continue
                conn.execute("UPDATE items SET path=?, filename=? WHERE image_id=?",
                             (new_abs, os.path.basename(new_abs), item["image_id"]))
                update_sidecar_collection(new_abs + ".json", clean)
                moved += 1
                self._prune_empty_dirs(os.path.dirname(old_abs))
            conn.execute("UPDATE collections SET name=? WHERE id=?", (clean, cid))
        out = {"ok": True, "id": cid, "name": clean, "moved": moved}
        if errors:
            out["msg"] = "%d 个文件搬移失败，对应索引保持原路径" % len(errors)
            out["failed"] = errors[:20]
        return out

    def move_to_collection(self, image_id, collection_id):
        """换集合 = 物理移动文件 + sidecar.collection 同步 + 索引 collection_id/path 同步。"""
        image_id, target = _db_int(image_id), _db_int(collection_id)
        if image_id is None:
            return {"ok": False, "reason": "bad_ref"}
        if target is None:
            return {"ok": False, "msg": "collection_id 不合法"}
        with self._db() as conn:
            row = conn.execute("SELECT image_id, path, collection_id FROM items WHERE image_id=?",
                               (image_id,)).fetchone()
            if row is None:
                return {"ok": False, "msg": "参考图不存在"}
            trow = conn.execute("SELECT name FROM collections WHERE id=?", (target,)).fetchone()
            if trow is None:
                return {"ok": False, "msg": "目标集合不存在"}
            row = dict(row)
            name = trow["name"]
            if row["collection_id"] == target:
                return {"ok": True, "moved": False, "path": row["path"]}
            new_abs = os.path.join(self.root, self._new_rel_for_collection(row, name))
            moved, error = self._move_files(row["path"], new_abs)
            if not moved:
                return {"ok": False, "msg": "文件搬移失败: %s" % error}
            conn.execute("UPDATE items SET collection_id=?, path=?, filename=? WHERE image_id=?",
                         (target, new_abs, os.path.basename(new_abs), image_id))
            update_sidecar_collection(new_abs + ".json", name)
            self._prune_empty_dirs(os.path.dirname(os.path.abspath(str(row["path"] or ""))))
            return {"ok": True, "moved": True, "path": new_abs, "collection": name}

    # ---------------------------------------------------------------- 缩略图
    def thumbnail(self, image_id, w=None):
        """等比 JPEG 缩略（PIL），缓存 <root>/.thumbs/<imageId>_<w>.jpg；不可用返回 None。"""
        image_id = _db_int(image_id)
        if image_id is None:
            return None
        width = min(THUMB_SIZE_MAX, max(THUMB_SIZE_MIN, _db_int(w) or THUMB_SIZE_DEFAULT))
        row = self.get(image_id)
        src = str((row or {}).get("path") or "")
        if not src or not os.path.isfile(src):
            return None
        cache = os.path.join(self.root, THUMB_DIR_NAME, "%d_%d.jpg" % (image_id, width))
        try:
            if os.path.isfile(cache):
                with open(cache, "rb") as f:
                    return f.read()
            os.makedirs(os.path.dirname(cache), exist_ok=True)
            from PIL import Image
            with Image.open(src) as im:
                thumb = im.convert("RGB")
                thumb.thumbnail((width, width))
                # 桥是 ThreadingHTTPServer：网格+详情会并发 miss 同一缓存名，
                # 直写会交错出坏 JPEG 且永不过期——先写唯一临时文件再原子落盘。
                tmp = "%s.%d_%d.tmp" % (cache, os.getpid(), threading.get_ident())
                try:
                    thumb.save(tmp, "JPEG", quality=85)
                    os.replace(tmp, cache)
                finally:
                    if os.path.exists(tmp):
                        try:
                            os.remove(tmp)
                        except OSError:
                            pass
                # 容量闸在每次写入后走一遍（v1.1）：平时远低于上限，开销一次 listdir；
                # 刚写好的这张受保护，否则单张超限的缓存会立刻被自己清掉、下次请求又重画
                self._prune_thumb_cache(keep={os.path.basename(cache)})
        except Exception:
            return None
        try:
            with open(cache, "rb") as f:
                return f.read()
        except OSError:
            return None

    def _prune_thumb_cache(self, keep=()):
        """.thumbs 容量闸（v1.1 第 5 条）：总字节超过 THUMB_CACHE_MAX_BYTES 时按 mtime 从旧到新删，
        keep 里的文件名（刚写好的那张）受保护。缩略图写入后调用；删不掉（正被读）留给下次。"""
        cache_dir = os.path.join(self.root, THUMB_DIR_NAME)
        try:
            names = os.listdir(cache_dir)
        except OSError:
            return                      # 目录还不存在/不可读：没有可清理的东西
        keep = {os.path.normcase(str(k)) for k in keep}
        entries, total = [], 0
        for name in names:
            p = os.path.join(cache_dir, name)
            if not os.path.isfile(p):
                continue
            try:
                st = os.stat(p)
            except OSError:
                continue
            total += st.st_size
            entries.append((st.st_mtime, st.st_size, p))
        for _mtime, size, p in sorted(entries):
            if total <= THUMB_CACHE_MAX_BYTES:
                break
            if os.path.normcase(os.path.basename(p)) in keep:
                continue
            try:
                os.unlink(p)
                total -= size
            except OSError:
                pass

    def _drop_thumb_cache(self, image_id):
        """删除单图时顺手清它的缩略图缓存（v1.1 第 5 条）。

        缓存名固定 <imageId>_<w>.jpg，前缀里的下划线保证 1_ 不会误伤 12_、123_。"""
        cache_dir = os.path.join(self.root, THUMB_DIR_NAME)
        try:
            names = os.listdir(cache_dir)
        except OSError:
            return
        prefix = "%d_" % int(image_id)
        for name in names:
            if name.startswith(prefix) and name.endswith(".jpg"):
                try:
                    os.unlink(os.path.join(cache_dir, name))
                except OSError:
                    pass

    # ---------------------------------------------------------------- 文件搬移内部件
    @staticmethod
    def _collection_name(conn, collection_id):
        row = conn.execute("SELECT name FROM collections WHERE id=?",
                           (collection_id,)).fetchone()
        return row["name"] if row is not None else ""

    def _rel_parts(self, path):
        """绝对路径 → 相对 root 的段列表；不在根内（或空）返回 None。"""
        try:
            rel = os.path.relpath(str(path or ""), self.root)
        except ValueError:
            return None
        if rel.startswith(".."):
            return None
        parts = [p for p in rel.split(os.sep) if p]
        return parts or None

    def _new_rel_for_collection(self, row, collection_name):
        """换集合/改名的新相对路径：保住底模/年月/文件名三级只换第一段；形状异常退化两段
        （<集合>/<文件名>），保证文件永远不逃出集合目录。"""
        parts = self._rel_parts(row.get("path") or "")
        if parts and len(parts) >= 4:
            return os.path.join(collection_name, *parts[1:])
        return os.path.join(collection_name, os.path.basename(str(row.get("path") or "")))

    def _move_files(self, old_path, new_abs):
        """搬原图 + sidecar。moved=True 表示落点已是 new_abs（原图缺架也算，索引要跟新落点走）；
        只有 OSError 才算失败。目标目录先建好。"""
        try:
            os.makedirs(os.path.dirname(new_abs), exist_ok=True)
            if os.path.isfile(str(old_path or "")):
                os.replace(str(old_path), new_abs)
            if os.path.isfile(str(old_path or "") + ".json"):
                os.replace(str(old_path) + ".json", new_abs + ".json")
        except OSError as e:
            return False, str(e)
        return True, ""

    def _prune_empty_dirs(self, directory):
        """搬走/删除后向上清理空目录（到 root 为止）；root 与 .thumbs 永不清理。"""
        node = str(directory or "")
        root = os.path.normpath(self.root)
        if self._rel_parts(node) is None:
            return                        # 不在根内的路径绝不向上碰（也防跨盘 dirname 死循环）
        while node and os.path.normpath(node) != root:
            try:
                if not os.path.isdir(node) or os.listdir(node):
                    return
                os.rmdir(node)
            except OSError:
                return
            node = os.path.dirname(node)
