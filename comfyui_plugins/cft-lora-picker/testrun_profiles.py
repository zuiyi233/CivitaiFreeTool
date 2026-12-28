# -*- coding: utf-8 -*-
"""批量试跑：LoRA 测试档案（触发词 / 提示词规范 / 强度）的自动提取与合并。

档案分两层：
- 自动层：从扫描索引的侧车元数据（trainedWords / activation_text / description）提取；
- 覆盖层：用户手动保存的覆盖（存 Store.profiles，按 lora_key 同步，LWW）。
resolve() 把两层合并成前端/任务使用的有效档案；覆盖层里的 None / 空串表示「跟随自动/家族默认」。
"""

import re

try:
    from . import testrun_templates
except ImportError:  # relay.py 独立运行时按顶层模块导入
    import testrun_templates

TRIGGER_MODES = ("prepend", "append", "off")
PROMPT_MODES = ("family", "tags", "natural", "custom")
MAX_TRIGGER = 400
MAX_PROMPT = 4000
MAX_NEGATIVE = 1000
MAX_NOTES = 500
CACHE_VERSION = 1  # 提取规则变化时 +1，旧 profile_cache.json 自动失效

_EMOJI_RE = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F\u2B50\u2B06\u2194-\u21AA]+")
_LABEL_RE = re.compile(
    r"(?:words?|trigger(?:\s+words?)?)\s*[（(]\s*([^）)\n]{0,30}?)\s*[）)]\s*[:：]\s*", re.I)
_TRIGGER_DESC_RE = re.compile(r"trigger\s+(?:prompts?|words?)\s*[:：]\s*([^\n]+)", re.I)
_CN_TRIGGER_COLON_RE = re.compile(r"(?:基础)?触发词\s*[:：]\s*([^\n]+)")
_CN_TRIGGER_LABEL_RE = re.compile(r"(?:基础)?触发词[^：:\n，,。；;\-]{0,18}[:：]\s*([^\n]+)")
_CN_TRIGGER_IS_RE = re.compile(r"(?:基础)?触发词\s*(?:为|是)\s*([^\n]+)")
_CN_TRIGGER_BARE_RE = re.compile(
    r"(?:基础)?触发词\s*(?:Trigger\s+Word\s*)?[:：]?\s*(@?[A-Za-z0-9_@.\-]+)", re.I)
_NO_TRIGGER_RE = re.compile(
    r"(?:no|zero|doesn['’]?t\s+need\s+a?|does\s+not\s+need\s+a?|no\s+need\s+for\s+a?)\s+"
    r"(?:specific\s+|fixed\s+|required\s+)?(?:trigger\s+words?|tigger\s+words?)|"
    r"no\s+tigger\s+word|no\s+trigger\s+(?:words?\s+)?(?:required|needed)|"
    r"no\s+activation\s+tags?\s+required|"
    r"无(?:需|需固定|需任何|需输入|需输入任何|需添加|需额外|需使用)?触发词|无需固定触发词|"
    r"不需要触发词|没有触发词|不用触发词|无固定触发词|零触发词", re.I)
_NONE_VALUE_RE = re.compile(
    r"^(?:(?:none|n/?a|not\s+required|plug[\s-]*and[\s-]*play|"
    r"no\s+(?:specific\s+)?(?:trigger(?:\s+words?)?|required|needed))\b|"
    r"(?:无|无需|不需要|没有|不用|纯滑块))", re.I)
_TRIGGER_STOP_RE = re.compile(
    r"(?:\s+[-–—]\s+)|[（(]|(?:\.\s+(?=[A-Z]))|(?:character\s*:)|"
    r"\b(?:optional|recommended|recommendation|suggestion|weight|strength|note|tips?|trigger|"
    r"works?\s+without|this\s+lora|it\s+is|why|base\s*model|prompt|prompts|use|using|steps?|cfg|"
    r"sampler|resolution|online|version|type|effect|function|parameters?|positive|negative|postive|"
    r"tested|source|model|trained|good|can|should|you|if|the|please|feel|best|great|perfect|"
    r"supports?|compatible|requires?|default|example|sample|prompting|overview|description|"
    r"features|how|works?)\b", re.I)
_CN_STOP_RE = re.compile(
    r"[，,（()）]|(?:辅助提示词|触发词|推荐|建议|权重|强度|提示词|使用|放在|注意|说明|效果|参数|底模|步数|采样|"
    r"版本|作者|简介|核心|官方|无需|无触发词|不用|可以|如果|这个|需要|强调|英文|中文|句子|画风|"
    r"加载|配合|适用|支持|兼容|测试|训练|输入)")
_WEIGHT_RE = re.compile(
    r"recommended\s+(?:weight|strength)\s*[:：]?\s*([0-9]+(?:\.[0-9]+)?)"
    r"(?:\s*(?:~|～|–|—|-|to)\s*([0-9]+(?:\.[0-9]+)?))?", re.I)
_EXAMPLE_RE = re.compile(r"(?:example|sample)\s+prompt\s*[:：]\s*([^\n]+)", re.I)
_STOP_RE = re.compile(r"\b(?:optional|recommended|weight|strength|note|tips?|trigger)\b", re.I)
_PS_RE = re.compile(r"\bps\s*[:：]|\bnote\s*[:：]", re.I)


def _clean(text):
    s = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    s = _EMOJI_RE.sub(" ", s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\s*\n\s*", ", ", s)
    s = re.sub(r"\s*,\s*", ", ", s)
    s = re.sub(r"(,\s*){2,}", ", ", s)
    return s.strip(" ,;；。.、")


def _cap(text, limit):
    s = str(text or "").strip()
    return s[:limit].rstrip() if len(s) > limit else s


def _cut_trigger(text):
    cut = _TRIGGER_STOP_RE.search(text)
    if cut:
        text = text[:cut.start()]
    return _clean(text)


def _cut_cn_trigger(text):
    if "<|" in text:
        start = text.find("<|")
        end = text.rfind("|>")
        if end > start:
            return _clean(text[start:end + 2])
    cut = _CN_STOP_RE.search(text)
    if cut:
        text = text[:cut.start()]
    cut = _TRIGGER_STOP_RE.search(text)
    if cut:
        text = text[:cut.start()]
    return _clean(text)


def _none_value(text):
    return bool(text) and bool(_NONE_VALUE_RE.match(text))


def extract_trigger(entry):
    """返回 (trigger, source)；source ∈ words / activation / description / none / ""。"""
    entry = entry if isinstance(entry, dict) else {}
    words = entry.get("words")
    if isinstance(words, list):
        parts = []
        seen = set()
        for word in words:
            for token in _clean(word).split(", "):
                token = token.strip()
                if token and token.casefold() not in seen:
                    seen.add(token.casefold())
                    parts.append(token)
        if parts:
            return _cap(", ".join(parts), MAX_TRIGGER), "words"
    act = _clean(entry.get("activation_text"))
    if act:
        return _cap(act, MAX_TRIGGER), "activation"
    desc = str(entry.get("description") or "")
    if not desc:
        return "", ""
    if _NO_TRIGGER_RE.search(desc):
        return "", "none"
    match = _TRIGGER_DESC_RE.search(desc)
    if match:
        text = _cut_trigger(match.group(1))
        if _none_value(text):
            return "", "none"
        if text:
            return _cap(text, MAX_TRIGGER), "description"
    labels = list(_LABEL_RE.finditer(desc))
    if labels:
        parts = []
        for idx, label in enumerate(labels):
            end = labels[idx + 1].start() if idx + 1 < len(labels) else len(desc)
            chunk = _PS_RE.split(desc[label.end():end], maxsplit=1)[0]
            cleaned = _clean(chunk)
            if cleaned:
                parts.append(cleaned)
        if parts:
            return _cap(", ".join(parts), MAX_TRIGGER), "description"
    for pattern in (_CN_TRIGGER_COLON_RE, _CN_TRIGGER_LABEL_RE, _CN_TRIGGER_IS_RE):
        match = pattern.search(desc)
        if match:
            text = _cut_cn_trigger(match.group(1))
            if _none_value(text):
                return "", "none"
            if text:
                return _cap(text, MAX_TRIGGER), "description"
    match = _CN_TRIGGER_BARE_RE.search(desc)
    if match:
        text = _clean(match.group(1))
        if _none_value(text):
            return "", "none"
        if text:
            return _cap(text, MAX_TRIGGER), "description"
    return "", ""


def extract_strength(entry):
    """从描述里的 Recommended weight/strength 提取建议强度；范围取中值，没有返回 None。"""
    desc = str((entry or {}).get("description") or "")
    match = _WEIGHT_RE.search(desc)
    if not match:
        return None
    try:
        low = float(match.group(1))
        high = float(match.group(2)) if match.group(2) else None
    except ValueError:
        return None
    if high is not None and 0 < high <= 5 and high > low:
        low = (low + high) / 2.0
    if low <= 0 or low > 5:
        return None
    return round(low, 3)


def extract_example_prompt(entry):
    """从描述里提取示例提示词（Trigger prompts / Example prompt），供档案编辑器一键填入。"""
    desc = str((entry or {}).get("description") or "")
    if not desc:
        return ""
    match = _TRIGGER_DESC_RE.search(desc)
    if match:
        text = match.group(1)
        cut = _STOP_RE.search(text)
        if cut:
            text = text[:cut.start()]
        text = _clean(text)
        if text:
            return _cap(text, MAX_PROMPT)
    match = _EXAMPLE_RE.search(desc)
    if match:
        return _cap(_clean(match.group(1)), MAX_PROMPT)
    return ""


def _opt_float(value, low=-5.0, high=5.0):
    if value is None or value == "":
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num:
        return None
    return round(max(low, min(high, num)), 3)


def normalize_override(raw):
    """把前端/中转来的覆盖对象规整成固定字段；None / 空串表示跟随自动。"""
    raw = raw if isinstance(raw, dict) else {}
    trigger = raw.get("trigger")
    trigger = None if trigger is None else _cap(_clean(trigger), MAX_TRIGGER)
    trigger_mode = str(raw.get("trigger_mode") or "prepend")
    if trigger_mode not in TRIGGER_MODES:
        trigger_mode = "prepend"
    prompt_mode = str(raw.get("prompt_mode") or "family")
    if prompt_mode not in PROMPT_MODES:
        prompt_mode = "family"
    return {
        "trigger": trigger,
        "trigger_mode": trigger_mode,
        "prompt_mode": prompt_mode,
        "prompt_real": _cap(str(raw.get("prompt_real") or "").strip(), MAX_PROMPT),
        "prompt_cartoon": _cap(str(raw.get("prompt_cartoon") or "").strip(), MAX_PROMPT),
        "strength": _opt_float(raw.get("strength")),
        "strength_clip": _opt_float(raw.get("strength_clip")),
        "negative": _cap(str(raw.get("negative") or "").strip(), MAX_NEGATIVE),
        "notes": _cap(str(raw.get("notes") or "").strip(), MAX_NOTES),
    }


def has_override(override):
    ov = normalize_override(override)
    return bool(ov["trigger"] is not None or ov["strength"] is not None
                or ov["strength_clip"] is not None or ov["prompt_real"] or ov["prompt_cartoon"]
                or ov["negative"] or ov["notes"] or ov["trigger_mode"] != "prepend"
                or ov["prompt_mode"] != "family")


def normalize_auto(raw):
    """把自动档案（本地提取或中转共享来的）规整成固定字段。"""
    raw = raw if isinstance(raw, dict) else {}
    trigger = _cap(_clean(raw.get("trigger")), MAX_TRIGGER)
    source = str(raw.get("trigger_source") or "")
    if source not in ("words", "activation", "description", "none", ""):
        source = ""
    style = str(raw.get("prompt_style") or "natural")
    if style not in ("tags", "natural"):
        style = "natural"
    return {
        "trigger": trigger,
        "trigger_source": source,
        "strength": _opt_float(raw.get("strength")),
        "prompt_style": style,
        "example_prompt": _cap(_clean(raw.get("example_prompt")), MAX_PROMPT),
    }


def extract_auto(entry, template_id=""):
    """从侧车条目提取自动档案（可缓存；不含手动覆盖）。"""
    trigger, trigger_source = extract_trigger(entry)
    base_style = testrun_templates.prompt_style(template_id) if template_id else "natural"
    return normalize_auto({
        "trigger": trigger,
        "trigger_source": trigger_source,
        "strength": extract_strength(entry),
        "prompt_style": base_style,
        "example_prompt": extract_example_prompt(entry),
    })


def resolve(entry, override, template_id="", auto=None):
    """合并自动提取与手动覆盖，返回有效档案（含来源标记，供前端展示）。"""
    entry = entry if isinstance(entry, dict) else {}
    ov = normalize_override(override)
    auto = normalize_auto(auto) if isinstance(auto, dict) else extract_auto(entry, template_id)
    auto_trigger = str(auto.get("trigger") or "")
    auto_trigger_source = str(auto.get("trigger_source") or "")
    auto_strength = auto.get("strength")
    base_style = str(auto.get("prompt_style") or (
        testrun_templates.prompt_style(template_id) if template_id else "natural"))
    if ov["trigger"] is not None:
        trigger, trigger_source = ov["trigger"], "manual"
    else:
        trigger, trigger_source = auto_trigger, auto_trigger_source
    if ov["strength"] is not None:
        strength, strength_source = ov["strength"], "manual"
    elif auto_strength is not None:
        strength, strength_source = auto_strength, "description"
    else:
        strength, strength_source = None, "family"
    style = base_style
    if ov["prompt_mode"] == "tags":
        style = "tags"
    elif ov["prompt_mode"] == "natural":
        style = "natural"
    return {
        "trigger": trigger,
        "trigger_source": trigger_source,
        "trigger_mode": ov["trigger_mode"],
        "prompt_mode": ov["prompt_mode"],
        "prompt_style": style,
        "prompt_real": ov["prompt_real"],
        "prompt_cartoon": ov["prompt_cartoon"],
        "strength": strength,
        "strength_source": strength_source,
        "strength_clip": ov["strength_clip"],
        "negative": ov["negative"],
        "notes": ov["notes"],
        "auto": {
            "trigger": auto_trigger,
            "trigger_source": auto_trigger_source,
            "strength": auto_strength,
            "prompt_style": base_style,
            "example_prompt": str(auto.get("example_prompt") or ""),
        },
        "overrides": ov,
    }


def assemble_prompt(template_prompt, trigger="", trigger_mode="prepend", custom_prompt=""):
    """把模板提示词、触发词与自定义提示词拼成最终提示词（自定义里的 {trigger} 会被替换）。"""
    base = str(template_prompt or "").strip()
    trig = str(trigger or "").strip()
    custom = str(custom_prompt or "").strip()
    if custom:
        return custom.replace("{trigger}", trig).strip()
    if not trig or trigger_mode == "off":
        return base
    if trigger_mode == "append":
        return (base + ", " + trig).strip(" ,")
    return (trig + ", " + base).strip(" ,")
