# -*- coding: utf-8 -*-
"""CFT Image Picker — CivitaiFreeTool 的 ComfyUI 图像选择器插件。

节点：CftLoadImage（CFT 图像选择器）、CftSaveToReference（生成图存入参考图库，P3）。
前端：web/js/*（选择器弹窗 + 节点缩略图 + 入库状态小字）。
路由：/cftimg/library（reference|media|input|output）、/cftimg/preview、/cftimg/output_meta、
     /cftimg/resolve、/cftimg/reveal、/cftimg/save_to_reference、/cftimg/collect（批量收藏入库）、
     /cftimg/hello、/cftimg/diag、/cftimg/settings。
无第三方依赖（Pillow 随 ComfyUI 自带）。
"""

VERSION = "0.6.0"
WEB_DIRECTORY = "./web"

from .nodes import CftLoadImage, CftSaveToReference  # noqa: E402

NODE_CLASS_MAPPINGS = {"CftLoadImage": CftLoadImage, "CftSaveToReference": CftSaveToReference}
NODE_DISPLAY_NAME_MAPPINGS = {"CftLoadImage": CftLoadImage.NAME,
                              "CftSaveToReference": CftSaveToReference.NAME}

try:
    from .server_routes import register_routes  # noqa: E402
    register_routes()
except Exception as e:  # 路由挂了只降级选择器数据面，节点本体必须能加载
    print("[cft-image-picker] 路由注册失败（选择器将不可用，节点仍可手动配 img_ref JSON）：%s" % e)

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
