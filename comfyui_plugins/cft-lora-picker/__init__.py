# -*- coding: utf-8 -*-
"""CFT LoRA Picker — CivitaiFreeTool 的 ComfyUI LoRA 选择器插件。

节点：CftLoraStack（CFT LoRA 堆栈）。前端：web/js/*（选择器弹窗 + 节点 chips）。
路由：/cft/*（选择器数据、体检、下载队列、报告、快照、预设、诊断）。
无第三方依赖（Pillow 随 ComfyUI 自带）。
"""

VERSION = "0.14.0"
WEB_DIRECTORY = "./web"

from .nodes import CftLoraStack  # noqa: E402

NODE_CLASS_MAPPINGS = {"CftLoraStack": CftLoraStack}
NODE_DISPLAY_NAME_MAPPINGS = {"CftLoraStack": CftLoraStack.NAME}

try:
    from .server_routes import register_routes  # noqa: E402
    register_routes()
except Exception as e:  # 路由挂了只降级选择器数据面，节点本体必须能加载
    print("[cft-lora-picker] 路由注册失败（选择器将不可用，节点仍可手动配 JSON）：%s" % e)

try:
    from . import testrun  # noqa: E402
    testrun.ensure_lora_cache_registered()
    testrun.manager().autostart()
except Exception as e:  # 批量试跑挂了只影响试跑，不影响选择器与节点
    print("[cft-lora-picker] 批量试跑未启动：%s" % e)

try:
    from . import preflight  # noqa: E402
    if preflight.install():
        print("[cft-lora-picker] 提交前体检已挂载（设置 → 体检 可切换 off/warn/strict）")
except Exception as e:  # 预检挂了只影响拦截，不影响手动体检
    print("[cft-lora-picker] 提交前体检未挂载（手动体检仍可用）：%s" % e)

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
