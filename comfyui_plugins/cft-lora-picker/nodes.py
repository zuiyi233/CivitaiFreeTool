# -*- coding: utf-8 -*-
"""CftLoraStack 节点：按 JSON 列表顺序应用多个 LoRA。

列表由前端选择器写入 `loras_json`（字符串）：
  [{"name": "<lora_name>", "sm": 0.8, "sc": 1.0, "on": true}, ...]
  name  = folder_paths.get_filename_list("loras") 的相对路径（与 LoraLoader 一致）
  sm/sc = 模型侧 / CLIP 侧强度；on = 是否启用（False 的条目跳过但保留在列表里）

缺文件 / JSON 坏掉都显式报错（Debug-First），不做静默跳过。
"""

import json

import folder_paths
from nodes import LoraLoader

from . import scanner


class CftLoraStack:
    NAME = "CFT LoRA 堆栈（选择器）"

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": ("MODEL",),
                "clip": ("CLIP",),
                "loras_json": ("STRING", {"default": "[]"}),
            },
        }

    RETURN_TYPES = ("MODEL", "CLIP")
    FUNCTION = "load_loras"
    CATEGORY = "CivitaiFreeTool"

    DESCRIPTION = "从 CFT 选择器多选 LoRA，按列表顺序依次应用。点击节点上的「从库中选择」打开选择器。"

    def load_loras(self, model, clip, loras_json):
        try:
            entries = json.loads(loras_json or "[]")
        except ValueError:
            raise RuntimeError("CFT LoRA 堆栈：loras_json 不是合法 JSON，请重新用选择器写入")
        if not isinstance(entries, list):
            raise RuntimeError("CFT LoRA 堆栈：loras_json 应为列表")
        missing = []
        ambiguous = []
        aliased = []
        plan = []
        for e in entries:
            if not isinstance(e, dict) or e.get("on") is False:
                continue
            name = str(e.get("name") or "")
            sm = float(e.get("sm", 1.0))
            sc = float(e.get("sc", e.get("sm", 1.0)))
            if not name or (sm == 0 and sc == 0):
                continue
            full = folder_paths.get_full_path("loras", name)
            if full:
                plan.append((name, sm, sc))
                continue
            # 导入别人的工作流时，引用名是作者机器上的英文名；本地文件可能已翻译成中文。
            # 只按当前文件名找不到时，查对照名（旧文件名 / C 站名 / 原始下载名 / 中文译名）。
            hits = scanner.resolve_alias(name)
            if len(hits) == 1:
                aliased.append((name, hits[0]))
                plan.append((hits[0], sm, sc))
            elif len(hits) > 1:
                ambiguous.append((name, hits))
            else:
                missing.append(name)
        if ambiguous:
            raise RuntimeError(
                "CFT LoRA 堆栈：%d 个引用对应多个本地文件，无法替你选择（请在节点上重新选）：%s"
                % (len(ambiguous),
                   "；".join("%s → %s" % (name, " / ".join(hits[:4]))
                            for name, hits in ambiguous[:4])))
        if missing:
            raise RuntimeError("CFT LoRA 堆栈：找不到 %d 个 LoRA 文件：%s"
                               % (len(missing), "；".join(missing[:6])))
        if aliased:
            print("[cft-lora-picker] 按对照名匹配 %d 个 LoRA：%s"
                  % (len(aliased), "；".join("%s → %s" % pair for pair in aliased[:6])))
        for name, sm, sc in plan:
            model, clip = LoraLoader().load_lora(model, clip, name, sm, sc)
        return (model, clip)
