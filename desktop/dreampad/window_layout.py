"""Persist and restore explicitly captured Windows desktop layouts."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import asdict, dataclass
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
from PySide6.QtCore import QObject, QRunnable, Signal


@dataclass(frozen=True)
class Window:
    executable: str
    window_class: str
    title: str
    x: int
    y: int
    width: int
    height: int
    maximized: bool

    @property
    def identity(self) -> tuple[str, str, str]:
        return self.executable.casefold(), self.window_class, self.title


def _read(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read saved window layouts: {exc}") from exc
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("layouts"), dict):
        raise ValueError("Invalid saved window layout file.")
    return data["layouts"]


def _write(path: Path, layouts: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            json.dump({"version": 1, "layouts": layouts}, file, ensure_ascii=False, indent=2)
            file.write("\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load_layout(path: Path, profile_id: str, button_id: str) -> list[Window] | None:
    profiles = _read(path)
    profile = profiles.get(profile_id, {})
    if not isinstance(profile, dict):
        raise ValueError("Invalid saved window layout profile.")
    raw = profile.get(button_id)
    if raw is None:
        return None
    if not isinstance(raw, list) or not raw or len(raw) > 256:
        raise ValueError("Invalid saved window layout.")
    windows = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Invalid saved window entry.")
        try:
            window = Window(**item)
        except TypeError as exc:
            raise ValueError("Invalid saved window entry.") from exc
        if (not all(isinstance(value, str) and value for value in
                    (window.executable, window.window_class, window.title))
                or not all(type(value) is int for value in
                           (window.x, window.y, window.width, window.height))
                or window.width <= 0 or window.height <= 0 or type(window.maximized) is not bool):
            raise ValueError("Invalid saved window entry.")
        windows.append(window)
    return windows


def save_layout(path: Path, profile_id: str, button_id: str, windows: list[Window]) -> None:
    if not windows:
        raise ValueError("No eligible windows were found; no layout was saved.")
    if len(windows) > 256:
        raise ValueError("The layout exceeds 256 windows.")
    layouts = _read(path)
    profile = layouts.setdefault(profile_id, {})
    if not isinstance(profile, dict):
        raise ValueError("Invalid saved window layout profile.")
    profile[button_id] = [asdict(window) for window in windows]
    _write(path, layouts)


def delete_layout(path: Path, profile_id: str, button_id: str) -> None:
    layouts = _read(path)
    profile = layouts.get(profile_id)
    if not isinstance(profile, dict) or button_id not in profile:
        raise ValueError("This button has no saved layout.")
    del profile[button_id]
    if not profile:
        del layouts[profile_id]
    _write(path, layouts)


class WindowsDesktop:
    def __init__(self) -> None:
        if sys.platform != "win32":
            raise OSError("Window layouts require Windows.")
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
        self.callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        self.user.EnumWindows.argtypes = [self.callback_type, wintypes.LPARAM]
        self.user.EnumWindows.restype = wintypes.BOOL
        for name in ("IsWindowVisible", "IsIconic", "IsZoomed"):
            function = getattr(self.user, name)
            function.argtypes, function.restype = [wintypes.HWND], wintypes.BOOL
        self.user.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
        self.user.GetWindow.restype = wintypes.HWND
        self.user.GetShellWindow.restype = wintypes.HWND
        self.user.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        self.user.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        self.user.GetWindowTextLengthW.restype = ctypes.c_int
        self.user.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.user.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        self.user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        self.user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        self.user.GetWindowRect.restype = wintypes.BOOL
        self.user.MonitorFromRect.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD]
        self.user.MonitorFromRect.restype = wintypes.HANDLE
        self.user.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        self.user.SetForegroundWindow.argtypes = [wintypes.HWND]
        self.user.SetForegroundWindow.restype = wintypes.BOOL
        self.user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                           ctypes.c_int, ctypes.c_int, wintypes.UINT]
        self.user.SetWindowPos.restype = wintypes.BOOL
        self.kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.kernel.OpenProcess.restype = wintypes.HANDLE
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                          ctypes.POINTER(wintypes.DWORD)]
        self.kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
        self.dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]

    def enumerate(self, include_minimized: bool = False) -> tuple[list[tuple[int, Window]], list[str]]:
        windows: list[tuple[int, Window]] = []
        errors: list[str] = []

        @self.callback_type
        def visit(hwnd, _):
            if (hwnd == self.user.GetShellWindow() or not self.user.IsWindowVisible(hwnd)
                    or (not include_minimized and self.user.IsIconic(hwnd))
                    or self.user.GetWindow(hwnd, 4) or self.user.GetWindowLongPtrW(hwnd, -20) & 0x80):
                return True
            cloaked = wintypes.DWORD()
            if self.dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) == 0 and cloaked.value:
                return True
            length = min(self.user.GetWindowTextLengthW(hwnd), 2048)
            if length <= 0:
                return True
            title = ctypes.create_unicode_buffer(length + 1)
            kind = ctypes.create_unicode_buffer(256)
            self.user.GetWindowTextW(hwnd, title, len(title))
            if not title.value or not self.user.GetClassNameW(hwnd, kind, len(kind)):
                return True
            if kind.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
                return True
            pid = wintypes.DWORD()
            self.user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == os.getpid():
                return True
            handle = self.kernel.OpenProcess(0x1000, False, pid.value)
            if not handle:
                errors.append(f"{title.value}: cannot identify process")
                return True
            executable = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(executable))
            try:
                found = self.kernel.QueryFullProcessImageNameW(handle, 0, executable, ctypes.byref(size))
            finally:
                self.kernel.CloseHandle(handle)
            rect = wintypes.RECT()
            if not found or not self.user.GetWindowRect(hwnd, ctypes.byref(rect)):
                errors.append(f"{title.value}: cannot read window information")
                return True
            if rect.right <= rect.left or rect.bottom <= rect.top:
                return True
            windows.append((int(hwnd), Window(executable.value, kind.value, title.value, rect.left, rect.top,
                                             rect.right - rect.left, rect.bottom - rect.top,
                                             bool(self.user.IsZoomed(hwnd)))))
            return True

        if not self.user.EnumWindows(visit, 0):
            raise OSError(ctypes.get_last_error(), "Cannot enumerate desktop windows.")
        return windows, errors

    def activate(self, handle: int) -> None:
        if self.user.IsIconic(handle):
            self.user.ShowWindow(handle, 9)
        if not self.user.SetForegroundWindow(handle):
            raise OSError("Windows refused to activate the application window.")

    def restore(self, handle: int, window: Window) -> None:
        rect = wintypes.RECT(window.x, window.y, window.x + window.width, window.y + window.height)
        if not self.user.MonitorFromRect(ctypes.byref(rect), 0):
            raise OSError("Saved window position is outside the current monitors.")
        self.user.ShowWindow(handle, 9)
        if not self.user.SetWindowPos(handle, None, window.x, window.y, window.width, window.height, 0x0014):
            raise OSError(ctypes.get_last_error(), "Cannot position window.")
        if window.maximized:
            self.user.ShowWindow(handle, 3)


def capture_layout(desktop: WindowsDesktop) -> tuple[list[Window], list[str]]:
    entries, errors = desktop.enumerate()
    return [window for _, window in entries], errors


def restore_layout(desktop: WindowsDesktop, saved: list[Window]) -> tuple[int, list[str]]:
    entries, errors = desktop.enumerate(include_minimized=True)
    by_identity: dict[tuple[str, str, str], list[int]] = {}
    for handle, window in entries:
        by_identity.setdefault(window.identity, []).append(handle)
    counts: dict[tuple[str, str, str], int] = {}
    for window in saved:
        counts[window.identity] = counts.get(window.identity, 0) + 1
    assignments: dict[int, int] = {}
    used: set[int] = set()
    unresolved: list[int] = []
    for index, window in enumerate(saved):
        handles = by_identity.get(window.identity, [])
        if len(handles) == 1 and counts[window.identity] == 1:
            assignments[index] = handles[0]
            used.add(handles[0])
        elif not handles and counts[window.identity] == 1:
            unresolved.append(index)
    remaining: dict[tuple[str, str], list[int]] = {}
    for handle, window in entries:
        if handle not in used:
            remaining.setdefault(window.identity[:2], []).append(handle)
    pending: dict[tuple[str, str], list[int]] = {}
    for index in unresolved:
        pending.setdefault(saved[index].identity[:2], []).append(index)
    unassigned_counts: dict[tuple[str, str], int] = {}
    for index, window in enumerate(saved):
        if index not in assignments:
            identity = window.identity[:2]
            unassigned_counts[identity] = unassigned_counts.get(identity, 0) + 1
    for identity, indices in pending.items():
        handles = remaining.get(identity, [])
        if len(indices) == len(handles) == unassigned_counts[identity] == 1:
            assignments[indices[0]] = handles[0]
    restored = 0
    for index, window in enumerate(saved):
        handle = assignments.get(index)
        if handle is None:
            errors.append(f"{window.title}: window missing or ambiguous")
            continue
        try:
            desktop.restore(handle, window)
        except OSError as exc:
            errors.append(f"{window.title}: {exc}")
        else:
            restored += 1
    return restored, errors


class LayoutSignals(QObject):
    finished = Signal(str, str, str, object, object, str)


class LayoutOperation(QRunnable):
    def __init__(self, profile_id: str, button_id: str, operation: str,
                 saved: list[Window] | None, signals: LayoutSignals) -> None:
        super().__init__()
        self.profile_id, self.button_id, self.operation = profile_id, button_id, operation
        self.saved, self.signals = saved, signals

    def run(self) -> None:
        try:
            desktop = WindowsDesktop()
            if self.operation == "capture":
                result, warnings = capture_layout(desktop)
            elif self.operation == "restore" and self.saved is not None:
                result, warnings = restore_layout(desktop, self.saved)
            else:
                raise ValueError("Invalid window layout operation.")
        except Exception as exc:
            logging.getLogger(__name__).exception("Window layout operation failed")
            self.signals.finished.emit(self.profile_id, self.button_id, self.operation, None, [], str(exc))
        else:
            self.signals.finished.emit(self.profile_id, self.button_id, self.operation, result, warnings, "")
