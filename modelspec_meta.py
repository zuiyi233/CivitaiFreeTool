"""safetensors 头部 modelspec 注入 —— 默认关闭，开启必须记双哈希。

为什么默认关：**头就是文件字节的一部分**。往头部写 `modelspec.*` 会改变整份文件的 SHA256，
而这条 SHA256 现在被三处当身份用——下载校验（`expected_sha256`/`actual_sha256`）、扩展端哈希级
去重、模型更新影响分析与回滚。所以本模块的产物必须同时登记：

    original_sha256  C 站那份档（比对基准，永远不变）
    local_sha256     改头之后盘上这份
    modelspec_annotated  true

校验侧看到 `modelspec_annotated` 就拿 `original_sha256` 去比 C 站档，**绝不**把「改过头」
报成校验失败，也绝不拿 `local_sha256` 去比 C 站档。契约见 docs/example-media-flatten-contract.md §5。

这枚锚**同时写进文件头**（`modelspec.original_sha256`）：`model_manager.find_info_file` 优先返回
`.civitai.info`（C 站原文、没有我们的键），只把双哈希登记在 `<名>.json` 里的话校验侧根本读不到，
照样判成损坏。校验侧用 `modelspec_meta.annotation_of()` 读头部这份 —— 文件自己说明自己。

偏移量安全性：safetensors 里每个张量的 `data_offsets` 是**相对数据段起点**（头 JSON 之后）的，
不是绝对文件偏移。所以头部变长只是把整段数据往后推，张量表原样照抄即可——但必须保留
「数据段起点 8 字节对齐」这条，用空格把头 JSON 补齐（官方实现就是这么做的，缺了它某些
严格按 8 字节 mmap 的加载器会读到错位）。
"""

import hashlib
import json
import os

import model_routing

HEADER_CAP = model_routing.MAX_HEADER_SIZE

# 底模家族 → modelspec.architecture。认不出就不写这个键：编一个错的 architecture 比不写更坏，
# 下游会按它选加载器（写错等于把模型标成另一类东西）。
ARCHITECTURE_BY_FAMILY = {
    "wan2.1": "lora-dit-wan",
    "wan2.2": "lora-dit-wan",
    "hunyuan": "lora-dit-hunyuan",
    "ltx-video": "lora-dit-ltxv",
    "minimax-h3": "lora-dit-h3",
    "flux.1": "lora-dit-flux",
    "kontext": "lora-dit-flux-kontext",
    "qwen-image": "lora-dit-qwen",
    "krea": "lora-dit-krea",
    "moss-image": "lora-dit-moss",
    "kolors": "lora-dit-kolors",
    "sdxl": "lora-diffusion-sdxl",
    "sd1.5": "lora-diffusion-sd15",
    "sd1.4": "lora-diffusion-sd14",
    "pony": "lora-diffusion-pony",
    "illustrious": "lora-diffusion-illustrious",
    "noobai": "lora-diffusion-noobai",
    "anima": "lora-diffusion-anima",
    "hidream": "lora-diffusion-hidream",
}


def sha256_of(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def read_header(path):
    """(头 JSON dict, 头长度 N, 数据段起点) —— 结构非法返回 (None, 0, 0)。"""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(8)
            if len(head) < 8:
                return None, 0, 0
            n = int.from_bytes(head, "little")
            if n <= 0 or n > HEADER_CAP or 8 + n > size:
                return None, 0, 0
            blob = f.read(n)
    except OSError:
        return None, 0, 0
    # parse_safetensors_header 要的是「8 字节长度前缀 + 头 JSON」整串，前缀必须是真的 n，
    # 补零会让它按 `n <= 0` 判非法头（第一版就踩在这里，症状是"头读不出来"而不是报错）。
    data = model_routing.parse_safetensors_header(n.to_bytes(8, "little") + blob)
    if data is None:
        return None, 0, 0
    return data, n, 8 + n


def build_spec(info, base_model=None, model_name=None, author=None):
    """C 站 info → 要写进 `__metadata__` 的键。只写有值可写的，绝不猜。"""
    raw = base_model if base_model is not None else (info or {}).get("baseModel") or ""
    family = model_routing.base_model_family(raw)
    spec = {}
    title = model_name if model_name is not None else (info or {}).get("name")
    if title:
        spec["modelspec.title"] = str(title)[:300]
    arch = ARCHITECTURE_BY_FAMILY.get(family)
    if arch:
        spec["modelspec.architecture"] = arch
    if family:
        spec["modelspec.base_model_family"] = family
    if raw:
        # raw 是 C 站原文：i2v / t2v 这类差异家族键抹平了，可装性判断只能靠它
        spec["modelspec.base_model"] = str(raw)[:120]
        spec["ss_base_model_version"] = str(raw)[:120]
    if author:
        spec["modelspec.author"] = str(author)[:120]
    words = (info or {}).get("trainedWords") or (info or {}).get("trained_words") or []
    words = [str(w) for w in words if isinstance(w, str) and w.strip()][:8]
    if words:
        joined = ", ".join(words)
        spec["modelspec.trigger_words"] = joined[:400]
        spec["ss_training_comment"] = spec["modelspec.trigger_words"]
    return spec


ORIGINAL_KEY = "modelspec.original_sha256"

# 头部里的键是带前缀的，读出来要摊成校验侧用的短字段名
_ANNOTATION_KEYS = {
    "original_sha256": ORIGINAL_KEY,
    "architecture": "modelspec.architecture",
    "base_model_family": "modelspec.base_model_family",
    "base_model": "modelspec.base_model",
}


def annotation_of(path):
    """头部里的 modelspec 记录：`{annotated, original_sha256, architecture, base_model_family, base_model}`。

    读的是文件自己那份头，不依赖侧车 —— `find_info_file` 优先 `.civitai.info`（C 站原文，没有我们的键），
    校验侧只信侧车就会把改过头的文件判成损坏。非 safetensors / 头读不出来一律 `annotated=False`。
    """
    out = {"annotated": False, "original_sha256": "", "architecture": "",
           "base_model_family": "", "base_model": ""}
    header, _n, _d = read_header(path)
    if not header:
        return out
    meta = header.get("__metadata__")
    if not isinstance(meta, dict):
        return out
    for field, key in _ANNOTATION_KEYS.items():
        v = meta.get(key)
        if isinstance(v, str) and v.strip():
            out[field] = v.strip().lower() if field == "original_sha256" else v.strip()
    out["annotated"] = any(str(k).startswith("modelspec.") for k in meta)
    return out


def annotate(path, spec, dry_run=False):
    """把 `spec` 合并进 safetensors 头的 `__metadata__`，原子重写。

    返回 `{ok, changed, reason, original_sha256, local_sha256}`。任何一条不满足就**不动文件**：
    不是 .safetensors、头读不出来、目标是重解析点、同目录不可写、剩余空间放不下第二份
    （改头是整份重写，350MB 的 LoRA 就要 350MB 余量）。

    `modelspec.original_sha256` 由这里补写，规则只有一条：**只在将要改字节时盖章，且绝不覆盖已有记录**。
    第二次改写若重新按当下文件算哈希，登记的就成了"第一次改完的那份"，C 站身份当场失真。"""
    out = {"ok": False, "changed": False, "reason": "", "original_sha256": "", "local_sha256": ""}
    p = str(path or "")
    if not p.lower().endswith(".safetensors"):
        out["reason"] = "只有 safetensors 有头部元数据可写（.ckpt/.pt 的 pickle 头不能这么改）"
        return out
    try:
        if os.path.islink(p) or _is_reparse(p):
            out["reason"] = "目标是指向别处的链接，拒绝改写"
            return out
        folder = os.path.dirname(os.path.abspath(p))
        if not os.access(folder, os.W_OK):
            out["reason"] = "模型所在目录不可写"
            return out
        size = os.path.getsize(p)
    except OSError as e:
        out["reason"] = "读取目标失败：%s" % str(e)[:80]
        return out
    header, n, data_start = read_header(p)
    if header is None:
        out["reason"] = "safetensors 头读不出来或结构非法，不动文件"
        return out
    meta = dict(header.get("__metadata__") or {})
    if not isinstance(meta, dict):
        out["reason"] = "头部 __metadata__ 不是对象，拒绝覆盖"
        return out
    additions = {k: str(v) for k, v in (spec or {}).items() if str(v)}
    merged = dict(meta)
    merged.update(additions)
    recorded = str(meta.get(ORIGINAL_KEY) or "")
    if merged == meta:
        out.update({"ok": True, "changed": False, "reason": "头部已经是这份元数据，未改写"})
        # 没动字节，但盘上这份和 C 站那份本来就可能不同（之前盖过章）。两个值各说各的，别混。
        out["original_sha256"] = recorded
        out["local_sha256"] = sha256_of(p) if recorded else ""
        return out
    # 只有真要改字节时才付一次整份哈希；且已有记录绝不覆盖，否则第二次改写会把身份锚到"第一次改完的产物"上
    original = recorded or sha256_of(p)
    merged[ORIGINAL_KEY] = original
    out["original_sha256"] = original
    if dry_run:
        out.update({"ok": True, "changed": True, "reason": "预览：将改写头部元数据"})
        return out
    new_header = dict(header)
    new_header["__metadata__"] = merged
    blob = json.dumps(new_header, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    # 数据段起点保持 8 字节对齐：不足就补空格（safetensors 官方口径）
    pad = (-len(blob)) % 8
    blob = blob + b" " * pad
    if len(blob) > HEADER_CAP:
        out["reason"] = "新头超出 %d 字节上限，拒绝写" % HEADER_CAP
        return out
    tmp = p + ".modelspec.tmp"
    if os.path.lexists(tmp):
        out["reason"] = "临时文件已存在（可能有并发写入），未改写"
        return out
    try:
        import shutil
        free = shutil.disk_usage(folder).free
        if free < size + (32 << 20):
            out["reason"] = "磁盘剩余空间放不下整份重写（需要约 %.1f MB）" % ((size + (32 << 20)) / 1048576.0)
            return out
    except OSError:
        out["reason"] = "无法确认磁盘剩余空间，未改写"
        return out
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        with os.fdopen(fd, "wb") as f:
            # 前缀那个 u64 是**头 JSON 的字节数**，不含这 8 字节自己（写成 8+len 会产出
            # 加载器读不出来的文件：它按前缀取 JSON，多算的 8 会把数据段开头吞进 JSON 里）。
            f.write(len(blob).to_bytes(8, "little"))
            f.write(blob)
            with open(p, "rb") as src:
                src.seek(data_start)
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
        # out["original_sha256"] 在改写前就定好了：这里不能再按盘上这份重算，
        # 否则第二次改写会把"第一次改完的产物"冒充 C 站那份。
        os.replace(tmp, p)
        out["local_sha256"] = sha256_of(p)
        out.update({"ok": True, "changed": True, "reason": ""})
    except OSError as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        out["reason"] = "改写失败，原文件未动：%s" % str(e)[:120]
    return out


def _is_reparse(path):
    try:
        import stat as _stat
        st = os.stat(path, follow_symlinks=False)
        return bool(getattr(st, "st_file_attributes", 0) & _stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except (OSError, ImportError, AttributeError):
        return False
