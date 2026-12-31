"""Independent text clipboard slot for DreamPad."""

import ctypes
from ctypes import wintypes
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import time


MAX_STATE_BYTES = 60_000
COPY_TIMEOUT = 2.0
CLIPBOARD_TIMEOUT = 2.0


def storage_mode() -> str:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        raise OSError("LOCALAPPDATA is required for clipboard configuration.")
    directory = Path(local_app_data) / "DreamPad" / "TextClipboard"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "config.json"
    try:
        with path.open("x", encoding="utf-8") as file:
            json.dump({"schema_version": 1, "storage": "session"}, file, indent=2)
            file.write("\n")
    except FileExistsError:
        pass
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read text clipboard configuration {path}: {exc}") from exc
    if (not isinstance(config, dict) or type(config.get("schema_version")) is not int
            or config["schema_version"] != 1 or config.get("storage") not in ("session", "persistent")):
        raise ValueError(f"Invalid text clipboard configuration: {path}")
    return config["storage"]


def send_shortcut(chord: str) -> None:
    from shortcuts import send_shortcut as send
    send(chord)


class Clipboard:
    def __init__(self) -> None:
        if os.name != "nt":
            raise OSError("Text clipboard requires Windows.")
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.user.GetForegroundWindow.restype = wintypes.HWND
        self.user.GetClipboardSequenceNumber.restype = wintypes.DWORD
        self.user.OpenClipboard.argtypes = [wintypes.HWND]
        self.user.OpenClipboard.restype = wintypes.BOOL
        self.user.CloseClipboard.restype = wintypes.BOOL
        self.user.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
        self.user.IsClipboardFormatAvailable.restype = wintypes.BOOL
        self.user.GetClipboardData.argtypes = [wintypes.UINT]
        self.user.GetClipboardData.restype = wintypes.HANDLE
        self.user.EmptyClipboard.restype = wintypes.BOOL
        self.user.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        self.user.SetClipboardData.restype = wintypes.HANDLE
        self.user.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p,
        ]
        self.user.CreateWindowExW.restype = wintypes.HWND
        self.user.DestroyWindow.argtypes = [wintypes.HWND]
        self.user.DestroyWindow.restype = wintypes.BOOL
        self.kernel.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        self.kernel.GlobalAlloc.restype = wintypes.HGLOBAL
        self.kernel.GlobalLock.argtypes = [wintypes.HGLOBAL]
        self.kernel.GlobalLock.restype = ctypes.c_void_p
        self.kernel.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        self.kernel.GlobalUnlock.restype = wintypes.BOOL
        self.kernel.GlobalSize.argtypes = [wintypes.HGLOBAL]
        self.kernel.GlobalSize.restype = ctypes.c_size_t
        self.kernel.GlobalFree.argtypes = [wintypes.HGLOBAL]
        self.kernel.GlobalFree.restype = wintypes.HGLOBAL
        self.kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        self.kernel.CreateMutexW.restype = wintypes.HANDLE
        self.kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self.kernel.WaitForSingleObject.restype = wintypes.DWORD
        self.kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
        self.kernel.ReleaseMutex.restype = wintypes.BOOL
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel.CloseHandle.restype = wintypes.BOOL
        self.owner = self.user.CreateWindowExW(0, "STATIC", "", 0, 0, 0, 0, 0, None, None, None, None)
        if not self.owner:
            raise ctypes.WinError(ctypes.get_last_error())

    def close(self) -> None:
        if not self.user.DestroyWindow(self.owner):
            raise ctypes.WinError(ctypes.get_last_error())

    @contextmanager
    def serialized(self):
        mutex = self.kernel.CreateMutexW(None, False, "Local\\DreamPadTextClipboard")
        if not mutex:
            raise ctypes.WinError(ctypes.get_last_error())
        acquired = False
        try:
            result = self.kernel.WaitForSingleObject(mutex, 5000)
            if result not in (0, 0x80):
                raise OSError("Another clipboard action is still running.")
            acquired = True
            yield
        finally:
            if acquired:
                self.kernel.ReleaseMutex(mutex)
            self.kernel.CloseHandle(mutex)

    @contextmanager
    def opened(self):
        deadline = time.monotonic() + CLIPBOARD_TIMEOUT
        while not self.user.OpenClipboard(self.owner):
            if time.monotonic() >= deadline:
                raise OSError("Windows clipboard is busy.")
            time.sleep(0.02)
        try:
            yield
        finally:
            if not self.user.CloseClipboard():
                raise ctypes.WinError(ctypes.get_last_error())

    def foreground(self) -> int:
        window = self.user.GetForegroundWindow()
        if not window:
            raise OSError("No active application for clipboard action.")
        return window

    def copy(self) -> str:
        with self.serialized():
            window = self.foreground()
            sequence = self.user.GetClipboardSequenceNumber()
            send_shortcut("Ctrl+C")
            deadline = time.monotonic() + COPY_TIMEOUT
            while self.user.GetClipboardSequenceNumber() == sequence:
                if self.foreground() != window:
                    raise OSError("Active application changed while copying.")
                if time.monotonic() >= deadline:
                    raise OSError("Copy failed: select text in the active application and try again.")
                time.sleep(0.02)
            if self.foreground() != window:
                raise OSError("Active application changed while copying.")
            with self.opened():
                if not self.user.IsClipboardFormatAvailable(13):
                    raise ValueError("The selection did not produce text.")
                handle = self.user.GetClipboardData(13)
                if not handle:
                    raise ctypes.WinError(ctypes.get_last_error())
                size = self.kernel.GlobalSize(handle)
                if not size or size > MAX_STATE_BYTES * 4 or size % 2:
                    raise ValueError("Copied text is too large or invalid.")
                address = self.kernel.GlobalLock(handle)
                if not address:
                    raise ctypes.WinError(ctypes.get_last_error())
                try:
                    raw = ctypes.string_at(address, size)
                finally:
                    self.kernel.GlobalUnlock(handle)
            end = next((i for i in range(0, len(raw), 2) if raw[i:i + 2] == b"\0\0"), -1)
            if end < 0:
                raise ValueError("Copied text is not terminated.")
            text = raw[:end].decode("utf-16-le")
            if not text:
                raise ValueError("The copied text is empty.")
            return text

    def paste(self, text: str) -> None:
        with self.serialized():
            window = self.foreground()
            raw = (text + "\0").encode("utf-16-le")
            memory = self.kernel.GlobalAlloc(0x0002, len(raw))
            if not memory:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                address = self.kernel.GlobalLock(memory)
                if not address:
                    raise ctypes.WinError(ctypes.get_last_error())
                try:
                    ctypes.memmove(address, raw, len(raw))
                finally:
                    self.kernel.GlobalUnlock(memory)
                with self.opened():
                    if self.foreground() != window:
                        raise OSError("Active application changed before pasting.")
                    if not self.user.EmptyClipboard():
                        raise ctypes.WinError(ctypes.get_last_error())
                    if not self.user.SetClipboardData(13, memory):
                        raise ctypes.WinError(ctypes.get_last_error())
                    memory = None
                if self.foreground() != window:
                    raise OSError("Active application changed before pasting; clipboard was updated.")
                send_shortcut("Ctrl+V")
            finally:
                if memory:
                    self.kernel.GlobalFree(memory)


def main() -> None:
    request = json.load(sys.stdin)
    if (not isinstance(request, dict) or request.get("version") != 1
            or request.get("event") not in ("press", "long_press")
            or not isinstance(request.get("state"), dict)):
        raise ValueError("Invalid text clipboard request.")
    mode = storage_mode()
    if mode == "session" and request.get("session_storage_supported") is not True:
        raise OSError("Session clipboard storage requires an updated DreamApp.")
    previous = request["state"]
    text = previous.get("text") if previous.get("storage") == mode else None
    if text is not None and (not isinstance(text, str) or not text or "\0" in text):
        raise ValueError("Invalid saved clipboard text.")

    badge = "READY" if text else "EMPTY"
    if request["event"] == "long_press":
        text = None
        message = "Clipboard slot cleared."
        badge = "EMPTY"
    else:
        try:
            clipboard = Clipboard()
            try:
                if text is None:
                    copied = clipboard.copy()
                    candidate = {"storage": mode, "text": copied}
                    if len(json.dumps(candidate, ensure_ascii=False).encode("utf-8")) > MAX_STATE_BYTES:
                        raise ValueError("Copied text exceeds the 60 KB clipboard slot limit.")
                    text = copied
                    message = "Text copied to this slot."
                    badge = "READY"
                else:
                    clipboard.paste(text)
                    message = "Text pasted from this slot."
                    badge = "READY"
            finally:
                clipboard.close()
        except (OSError, ValueError, UnicodeError) as exc:
            message = str(exc)
            badge = "ERROR"

    state = {"storage": mode}
    if text is not None:
        state["text"] = text
    if len(json.dumps(state, ensure_ascii=False).encode("utf-8")) > MAX_STATE_BYTES:
        raise ValueError("Copied text exceeds the 60 KB clipboard slot limit.")
    print(json.dumps({"state": state, "state_storage": mode, "badge": badge,
                      "message": message}, ensure_ascii=False))


if __name__ == "__main__":
    main()
