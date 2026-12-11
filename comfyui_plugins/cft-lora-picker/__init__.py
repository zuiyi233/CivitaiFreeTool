# -*- coding: utf-8 -*-
"""CFT LoRA Picker — CivitaiFreeTool 的 ComfyUI LoRA 选择器插件。

节点：CftLoraStack（CFT LoRA 堆栈）。前端：web/js/*（选择器弹窗 + 节点 chips）。
路由：/cft/loras、/cft/preview、/cft/detail、/cft/reveal。无第三方依赖（Pillow 随 ComfyUI 自带）。
"""

VERSION = "0.9.1"
WEB_DIRECTORY = "./web"

from .nodes import CftLoraStack  # noqa: E402

NODE_CLASS_MAPPINGS = {"CftLoraStack": CftLoraStack}
NODE_DISPLAY_NAME_MAPPINGS = {"CftLoraStack": CftLoraStack.NAME}

try:
    from .server_routes import register_routes  # noqa: E402
    register_routes()
except Exception as e:  # 路由挂了只降级选择器数据面，节点本体必须能加载
    print("[cft-lora-picker] 路由注册失败（选择器将不可用，节点仍可手动配 JSON）：%s" % e)

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
