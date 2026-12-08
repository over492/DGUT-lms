"""用 Windows DPAPI 保存密码。

CryptProtectData 加密后的密文只有**同一台机器、同一个 Windows 账户**能解开，
换机器或换用户都解不了，比明文或自写对称加密靠谱，且零第三方依赖。
"""
from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes

_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _make_blob(data: bytes):
    buf = ctypes.create_string_buffer(data, len(data))
    blob = _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    return blob, buf


def _crypt32():
    lib = ctypes.WinDLL("crypt32", use_last_error=True)
    for name in ("CryptProtectData", "CryptUnprotectData"):
        fn = getattr(lib, name)
        fn.argtypes = [
            ctypes.POINTER(_BLOB), wintypes.LPCWSTR, ctypes.POINTER(_BLOB),
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_BLOB),
        ]
        fn.restype = wintypes.BOOL
    return lib


def protect(text: str) -> str:
    """加密并 Base64；失败返回空串（调用方按“没记住”处理）。"""
    if not text:
        return ""
    try:
        lib = _crypt32()
        blob_in, _keep = _make_blob(text.encode("utf-8"))
        blob_out = _BLOB()
        ok = lib.CryptProtectData(
            ctypes.byref(blob_in), None, None, None, None,
            _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out),
        )
        if not ok:
            return ""
        try:
            raw = ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)
        return base64.b64encode(raw).decode("ascii")
    except Exception:
        return ""


def unprotect(encoded: str) -> str:
    """解密；失败返回空串。"""
    if not encoded:
        return ""
    try:
        raw = base64.b64decode(encoded)
        lib = _crypt32()
        blob_in, _keep = _make_blob(raw)
        blob_out = _BLOB()
        ok = lib.CryptUnprotectData(
            ctypes.byref(blob_in), None, None, None, None,
            _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out),
        )
        if not ok:
            return ""
        try:
            data = ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)
        return data.decode("utf-8", "replace")
    except Exception:
        return ""
