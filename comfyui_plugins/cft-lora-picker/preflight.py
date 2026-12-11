# -*- coding: utf-8 -*-
"""提交前自动体检：挂在 ComfyUI 的 `execution.validate_prompt` 上，入队前先查模型引用。

为什么不用前端钩子：前端可以绕过（API / 队列重放 / 脚本提交），而且换前端版本就失效。
服务端这次校验是唯一入口：ComfyUI 的 /prompt 路由在 put 进队列前一定会调它。

三档（设置 → 体检）：
  off     不跑（完全回到原行为）；
  warn    只记日志 + 推一条事件给已连的前端，不拦；
  strict  missing / ambiguous 直接拒绝入队，回 ComfyUI 原生 400 错误结构，
          前端会照常弹出错误提示——不是我们自己编的提示层。

`alias` 不拦：节点执行时会按对照名唯一命中自动修复，拦下来反而挡住能跑的工作流。
"""

import asyncio
import time

from . import model_health, state, workflow_refs

_LAST = {"at": 0.0, "mode": "", "problems": 0, "counts": {}, "items": [], "prompt_id": ""}
_INSTALLED = False


def check_prompt(prompt):
    """API prompt → {refs, results, counts, problems, items}。只读，不写盘。"""
    refs = workflow_refs.refs_from_prompt(prompt)
    cleaned = [{"type": r["type"], "name": r["name"], "node_type": r.get("node_type", "")} for r in refs]
    results = model_health.resolve_many(cleaned) if cleaned else []
    summary = workflow_refs.summarize(results)
    actionable = [r for r in results if r.get("status") in ("missing", "ambiguous")]
    return {
        "refs": refs,
        "results": results,
        "counts": summary["counts"],
        "problems": summary["problems"],
        "blocking": actionable,
    }


def last_result():
    return dict(_LAST)


def _remember(mode, payload, prompt_id):
    _LAST.update({
        "at": time.time(),
        "mode": mode,
        "problems": payload.get("problems") or 0,
        "counts": payload.get("counts") or {},
        "items": [{"type": r.get("type"), "name": r.get("name"), "status": r.get("status")}
                  for r in (payload.get("results") or []) if r.get("status") != "ok"][:40],
        "prompt_id": str(prompt_id or "")[:64],
    })


def _error_payload(payload):
    blocking = payload.get("blocking") or []
    lines = []
    for item in blocking[:6]:
        if item.get("status") == "ambiguous":
            lines.append("%s · %s → %s" % (workflow_refs.LABELS.get(item.get("type"), item.get("type")),
                                           item.get("name"), " / ".join(item.get("hits") or [])[:160]))
        else:
            lines.append("%s · %s" % (workflow_refs.LABELS.get(item.get("type"), item.get("type")),
                                      item.get("name")))
    more = "" if len(blocking) <= 6 else "；另有 %d 个" % (len(blocking) - 6)
    return {
        "type": "cft_missing_models",
        "message": "CFT 体检：%d 个模型引用对不上本地，已拦下这次提交" % len(blocking),
        "details": "；".join(lines) + more,
        "extra_info": {
            "missing": [i.get("name") for i in blocking if i.get("status") == "missing"][:20],
            "ambiguous": [i.get("name") for i in blocking if i.get("status") == "ambiguous"][:20],
            "hint": "在 CFT 体检面板里修复或下载后再提交；不需要拦截时把预检设为「只警告」或关闭。",
        },
    }


def _notify(payload):
    try:
        from server import PromptServer
        PromptServer.instance.send_sync("cft.preflight.warn", {
            "problems": payload.get("problems") or 0,
            "counts": payload.get("counts") or {},
            "items": [{"type": r.get("type"), "name": r.get("name"), "status": r.get("status")}
                      for r in (payload.get("results") or []) if r.get("status") in ("missing", "ambiguous")][:10],
        })
    except Exception:
        pass


def install():
    """包装 execution.validate_prompt；重复 import 只包一次，卸载不还原（进程生命周期内一致）。"""
    global _INSTALLED
    if _INSTALLED:
        return False
    import execution
    original = getattr(execution, "validate_prompt", None)
    if original is None or getattr(original, "_cft_preflight", False):
        return False

    async def wrapped(*args, **kwargs):
        valid = await original(*args, **kwargs)
        mode = state.config().get("preflight", "warn")
        if mode == "off" or not (isinstance(valid, (tuple, list)) and valid and valid[0]):
            return valid
        prompt = kwargs.get("prompt")
        if not isinstance(prompt, dict):
            for value in args:
                if isinstance(value, dict):
                    prompt = value
                    break
        if not isinstance(prompt, dict):
            return valid
        prompt_id = kwargs.get("prompt_id")
        if prompt_id is None and args:
            prompt_id = args[0]
        try:
            payload = await asyncio.get_running_loop().run_in_executor(None, check_prompt, prompt)
        except Exception as exc:      # 体检自身失败绝不能拦住正常生成
            state.record_error("preflight", exc)
            return valid
        _remember(mode, payload, prompt_id)
        if not payload.get("problems"):
            return valid
        if mode == "strict" and payload.get("blocking"):
            return (False, _error_payload(payload), [], {})
        _notify(payload)
        return valid

    wrapped._cft_preflight = True
    execution.validate_prompt = wrapped
    _INSTALLED = True
    return True
