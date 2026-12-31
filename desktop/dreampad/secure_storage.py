"""Windows user-scoped storage for future pairing credentials."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import hashlib
import hmac
import os
from pathlib import Path
import sys
import tempfile


_HEADER = b"DreamPad pairing secret v1\0"
_DIGEST_SIZE = hashlib.sha256().digest_size
_MAX_SECRET_BYTES = 4096
_MAX_PROTECTED_BYTES = 16384
_CRYPTPROTECT_UI_FORBIDDEN = 0x1


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(data: bytes, *, protect: bool) -> bytes:
    if sys.platform != "win32":
        raise OSError("Windows DPAPI is required for pairing credential storage.")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    function = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    description_type = wintypes.LPCWSTR if protect else ctypes.POINTER(wintypes.LPWSTR)
    function.argtypes = [
        ctypes.POINTER(_DataBlob), description_type, ctypes.POINTER(_DataBlob),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    function.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    input_buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source = _DataBlob(len(data), input_buffer)
    result = _DataBlob()
    try:
        description = "DreamPad pairing credential" if protect else None
        if not function(
            ctypes.byref(source), description, None, None, None,
            _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(result),
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        ctypes.memset(input_buffer, 0, len(input_buffer))
        if result.pbData:
            ctypes.memset(result.pbData, 0, result.cbData)
            if kernel32.LocalFree(result.pbData):
                raise ctypes.WinError(ctypes.get_last_error())


def save_pairing_secret(path: Path, secret: bytes) -> None:
    if not 1 <= len(secret) <= _MAX_SECRET_BYTES:
        raise ValueError("Invalid pairing secret size.")
    payload = _HEADER + hashlib.sha256(secret).digest() + secret
    protected = _dpapi(payload, protect=True)
    if not 1 <= len(protected) <= _MAX_PROTECTED_BYTES:
        raise ValueError("Invalid protected pairing secret size.")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent, delete=False) as file:
            temp_path = Path(file.name)
            file.write(protected)
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def load_pairing_secret(path: Path) -> bytes:
    with path.open("rb") as file:
        protected = file.read(_MAX_PROTECTED_BYTES + 1)
    if not 1 <= len(protected) <= _MAX_PROTECTED_BYTES:
        raise ValueError("Invalid protected pairing secret size.")
    payload = _dpapi(protected, protect=False)
    digest_end = len(_HEADER) + _DIGEST_SIZE
    secret = payload[digest_end:]
    if (
        not payload.startswith(_HEADER)
        or not 1 <= len(secret) <= _MAX_SECRET_BYTES
        or not hmac.compare_digest(payload[len(_HEADER):digest_end], hashlib.sha256(secret).digest())
    ):
        raise ValueError("Invalid pairing secret data.")
    return secret
