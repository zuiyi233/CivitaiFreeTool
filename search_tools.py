# -*- coding: utf-8 -*-
"""搜索查询语法：`type:lora base:sdxl author:x tag:y kind:models`。

解析失败不报错：未知键保留在文本里，交给普通检索；引号内的值允许空格。
"""
import re

KEYS = ("type", "base", "author", "tag", "kind")
_TOKEN_RE = re.compile(r'(\w+):(?:"([^"]*)"|(\S+))')


def parse(text):
    raw = str(text or "").strip()
    filters = {}
    rest = []
    position = 0
    for match in _TOKEN_RE.finditer(raw):
        rest.append(raw[position:match.start()])
        key = match.group(1).lower()
        value = (match.group(2) if match.group(2) is not None else match.group(3) or "").strip()
        if key in KEYS and value:
            filters[key] = value
        else:
            rest.append(match.group(0))
        position = match.end()
    rest.append(raw[position:])
    return {"text": " ".join(part for part in "".join(rest).split() if part)[:100],
            "filters": filters}
