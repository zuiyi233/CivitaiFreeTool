# -*- coding: utf-8 -*-
"""本机密钥保护：Windows DPAPI 加密配置里的敏感字段。

`user_config.json` 仍是唯一配置源；敏感字段写成 `dpapi:v1:<base64>`，
读取时透明解密。非 Windows 或 DPAPI 不可用时保持原值（明确降级，不伪装已加密），
避免在没有系统密钥库的平台上把配置变成无法迁移的格式。
"""
import base64
import ctypes
import os

PREFIX = "dpapi:v1:"
SECRET_KEYS = ("api_key", "translation_api_key", "baidu_key", "webhook_secret",
               "proxy_address")


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32),
                ("pbData", ctypes.POINTER(ctypes.c_char))]


def available():
    return os.name == "nt" and hasattr(ctypes, "windll")


def _crypt32():
    crypt32 = ctypes.windll.crypt32
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob), ctypes.c_wchar_p, ctypes.POINTER(_DataBlob),
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_DataBlob)]
    crypt32.CryptProtectData.restype = ctypes.c_int
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob), ctypes.POINTER(ctypes.c_wchar_p),
        ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_uint32, ctypes.POINTER(_DataBlob)]
    crypt32.CryptUnprotectData.restype = ctypes.c_int
    kernel32 = ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    return crypt32


def _blob(data):
    buf = ctypes.create_string_buffer(data, len(data))
    return _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _protect_bytes(data):
    crypt32 = _crypt32()
    in_blob, in_buf = _blob(data)
    out_blob = _DataBlob()
    if not crypt32.CryptProtectData(ctypes.byref(in_blob), "CivitaiFreeTool",
                                    None, None, None, 0, ctypes.byref(out_blob)):
        raise OSError("DPAPI 加密失败")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out_blob.pbData)
        del in_buf


def _unprotect_bytes(data):
    crypt32 = _crypt32()
    in_blob, in_buf = _blob(data)
    out_blob = _DataBlob()
    if not crypt32.CryptUnprotectData(ctypes.byref(in_blob), None, None, None, None,
                                      0, ctypes.byref(out_blob)):
        raise OSError("DPAPI 解密失败")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out_blob.pbData)
        del in_buf


def is_protected(value):
    return isinstance(value, str) and value.startswith(PREFIX)


def protect(value):
    if not isinstance(value, str) or not value or is_protected(value) or not available():
        return value
    try:
        return PREFIX + base64.b64encode(_protect_bytes(value.encode("utf-8"))).decode("ascii")
    except Exception:
        return value


def unprotect(value):
    if not is_protected(value):
        return value
    try:
        return _unprotect_bytes(base64.b64decode(value[len(PREFIX):])).decode("utf-8")
    except Exception:
        return ""


def protect_fields(cfg):
    if not isinstance(cfg, dict):
        return cfg
    for key in SECRET_KEYS:
        if key in cfg:
            cfg[key] = protect(cfg[key])
    return cfg


def unprotect_fields(cfg):
    if not isinstance(cfg, dict):
        return cfg
    for key in SECRET_KEYS:
        if key in cfg and is_protected(cfg[key]):
            cfg[key] = unprotect(cfg[key])
    return cfg
