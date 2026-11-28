# -*- coding: utf-8 -*-
"""CftLoadImage / CftSaveToReference 节点。

CftLoadImage：从 CFT 选择器的快照绝对路径直读图片。
img_ref widget（STRING，JSON）：
  {"src": "reference"|"input"|"media", "id": 123, "path": "<快照绝对路径>", "label": "显示名"}
  src=reference 时 id 是参考图库 image_id（int）；src=input 时 id 是 input 相对名（str）；
  src=media 时 id 是媒体资源库 item id（int）。

转换语义与 ComfyUI nodes.py LoadImage 一致：RGB → HWC 0-1 float32 → [1,H,W,3]；
MASK 有 alpha 时 = 1.0 - alpha（LoadImage 同语义），无 alpha 给全 1（不遮）。
Debug-First：JSON 坏 / 缺 path / 文件不存在一律显式报错，绝不静默降级。
执行不依赖桌面端运行——桌面端只在「选新图 / 刷列表 / 缩略图」时需要。

CftSaveToReference：生成图入库闭环（P3）——IMAGE 直通输出，save=True 时先落 PNG 到
output/（filename_prefix 命名，SaveImage 同款），再经本插件 /cftimg/save_to_reference
（进程内直调同一实现，免自环 HTTP）转调桌面端 /api/reference/save 的 localPath 分支。
桌面端离线只打印警告，不影响直通输出；PNG 写盘失败显式报错。
"""

import json
import os

import folder_paths
import torch


class CftLoadImage:
    NAME = "CFT 图像选择器（参考图库）"

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "img_ref": ("STRING", {"default": "{}"}),
            },
        }

    RETURN_TYPES = ("IMAGE", "MASK", "INT", "INT")
    RETURN_NAMES = ("image", "mask", "width", "height")
    FUNCTION = "load_image"
    CATEGORY = "CivitaiFreeTool"

    DESCRIPTION = ("从 CFT 图像选择器选一张参考图库或 input 目录的图，直读快照路径。"
                   "点击节点上的「从库中选择」打开选择器；桌面端离线时已选的图照常执行。")

    def load_image(self, img_ref):
        try:
            ref = json.loads(img_ref or "{}")
        except ValueError:
            raise RuntimeError("CFT 图像选择器：img_ref 不是合法 JSON，请点节点上的「从库中选择」重新选图")
        if not isinstance(ref, dict) or not str(ref.get("path") or "").strip():
            raise RuntimeError("CFT 图像选择器：img_ref 缺少 path（img_ref=%s），请点节点上的「从库中选择」重新选图"
                               % str(img_ref)[:120])
        path = str(ref["path"])
        image_id = ref.get("id", "?")
        if not os.path.isfile(path):
            raise RuntimeError(
                "CFT 图像选择器：图片文件不存在（image_id=%s）：%s\n"
                "文件可能被移动或删除，请点节点上的「从库中选择」重新选图，"
                "或到桌面端确认该参考图还在库里。" % (image_id, path))

        import numpy as np
        from PIL import Image, ImageOps

        with Image.open(path) as im:
            im.load()
            img = ImageOps.exif_transpose(im)

        has_alpha = "A" in img.getbands()
        image = img.convert("RGB")
        arr = np.array(image).astype(np.float32) / 255.0
        output = torch.from_numpy(arr)[None,]          # [1, H, W, 3] float32
        if has_alpha:
            alpha = np.array(img.getchannel("A")).astype(np.float32) / 255.0
            mask = (1.0 - torch.from_numpy(alpha)).unsqueeze(0)   # [1, H, W]
        else:
            mask = torch.ones((1, 64, 64), dtype=torch.float32)   # 不遮（占位尺寸同 LoadImage）
        width, height = image.size
        return (output, mask, int(width), int(height))


def _encode_png_batch(image, filename_prefix):
    """IMAGE tensor [B,H,W,C] 0-1 float32 → output 目录 PNG（SaveImage 同款命名与 clamp）。

    返回落盘绝对路径列表。写盘失败抛 RuntimeError——这一步失败必须显式暴露，绝不静默跳过。
    """
    import numpy as np
    from PIL import Image
    prefix = str(filename_prefix or "").strip() or "cft_saved"
    full_dir, filename, counter, _sub, _pfx = folder_paths.get_save_image_path(
        prefix, folder_paths.get_output_directory())
    os.makedirs(full_dir, exist_ok=True)
    paths = []
    for i in range(image.shape[0]):
        arr = (image[i].cpu().numpy() * 255.0).round().clip(0, 255).astype("uint8")
        file = "%s_%05d_.png" % (filename, counter)
        dest = os.path.join(full_dir, file)
        Image.fromarray(arr).save(dest, "PNG")
        paths.append(dest)
        counter += 1
    return paths


def _save_one_to_reference(local_path, collection):
    """单张落盘图 → 插件 save_to_reference 实现（与 POST /cftimg/save_to_reference 同一实现，
    进程内直调免自环 HTTP）。桌面端离线回 {"ok": false, "reason": "desktop_offline"}——
    调用方只打印警告，不影响直通输出。"""
    try:
        from . import server_routes
        return server_routes.save_to_reference_impl(
            {"localPath": local_path, "collection": str(collection or "")})
    except Exception as e:                       # 路由模块挂了不拖垮节点执行
        print("[cft-image-picker] CftSaveToReference：插件路由不可用，未入库：%s" % e)
        return {"ok": False, "reason": "route_unavailable", "msg": str(e)[:160]}


class CftSaveToReference:
    NAME = "CFT 存入参考图库"

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "image": ("IMAGE",),
                "collection": ("STRING", {"default": "ComfyUI 出图"}),
                "save": ("BOOLEAN", {"default": True}),
                "filename_prefix": ("STRING", {"default": "cft_saved"}),
            },
        }

    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("image",)
    FUNCTION = "save_and_pass"
    CATEGORY = "CivitaiFreeTool"

    DESCRIPTION = ("把生成的图存入 CFT 参考图库（桌面端 localPath 分支，不重新下载），"
                   "IMAGE 原样直通——串在 VAEDecode 与 SaveImage 之间做 A/B 时把 save 关掉。"
                   "桌面端未运行时只警告不入库，节点照常执行。")

    def save_and_pass(self, image, collection, save, filename_prefix):
        status = None
        if save:
            try:
                paths = _encode_png_batch(image, filename_prefix)
            except Exception as e:
                raise RuntimeError("CFT 存入参考图库：PNG 写盘失败（output 目录不可写或前缀非法）：%s"
                                   % str(e)[:160])
            statuses = []
            for p in paths:
                one = _save_one_to_reference(p, collection)
                statuses.append({"path": p,
                                 "ok": bool(one.get("ok")),
                                 "already": bool(one.get("already")),
                                 "savedPath": str(one.get("path") or ""),
                                 "collection": str(one.get("collection") or ""),
                                 "reason": str(one.get("reason") or ""),
                                 "msg": str(one.get("msg") or "")[:120]})
                if one.get("ok"):
                    print("[cft-image-picker] CftSaveToReference：%s → %s（集合「%s」）" % (
                        "已存在，跳过重复入库" if one.get("already") else "已入库",
                        one.get("path") or p, one.get("collection") or collection))
                else:
                    print("[cft-image-picker] CftSaveToReference：未入库（%s%s）：%s" % (
                        one.get("reason") or "unknown",
                        "，桌面端未运行" if one.get("desktop") is False else "", p))
            status = {"collection": str(collection or ""), "results": statuses}
        out = (image,)
        if status is not None:
            # ui.text 供前端节点内小字显示上次保存结果（成功/已存在/失败原因）；result 仍直通
            return {"ui": {"text": [json.dumps(status, ensure_ascii=False)]}, "result": out}
        return out
