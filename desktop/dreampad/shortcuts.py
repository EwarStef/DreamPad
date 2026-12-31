"""Send one configured keyboard chord on Windows."""

from __future__ import annotations

import ctypes
import re
import sys


_MODIFIERS = {"CTRL": 0x11, "ALT": 0x12, "SHIFT": 0x10, "WIN": 0x5B}
_KEYS = {
    "BACKSPACE": 0x08, "TAB": 0x09, "ENTER": 0x0D, "ESC": 0x1B,
    "SPACE": 0x20, "PAGEUP": 0x21, "PAGEDOWN": 0x22, "END": 0x23,
    "HOME": 0x24, "LEFT": 0x25, "UP": 0x26, "RIGHT": 0x27,
    "DOWN": 0x28, "INSERT": 0x2D, "DELETE": 0x2E,
    "VOLUMEMUTE": 0xAD, "VOLUMEDOWN": 0xAE, "VOLUMEUP": 0xAF,
    "MEDIANEXT": 0xB0, "MEDIAPREVIOUS": 0xB1, "MEDIASTOP": 0xB2,
    "MEDIAPLAYPAUSE": 0xB3,
    "BROWSERBACK": 0xA6, "BROWSERFORWARD": 0xA7, "BROWSERREFRESH": 0xA8,
    "BROWSERSTOP": 0xA9, "BROWSERSEARCH": 0xAA, "BROWSERFAVORITES": 0xAB,
    "BROWSERHOME": 0xAC, "LAUNCHMAIL": 0xB4, "LAUNCHMEDIA": 0xB5,
    "LAUNCHAPP1": 0xB6, "LAUNCHAPP2": 0xB7,
    "PRINTSCREEN": 0x2C, "CAPSLOCK": 0x14, "NUMLOCK": 0x90,
    "SCROLLLOCK": 0x91, "PAUSE": 0x13, "APPS": 0x5D,
    "NUMMULTIPLY": 0x6A, "NUMADD": 0x6B, "NUMSUBTRACT": 0x6D,
    "NUMDECIMAL": 0x6E, "NUMDIVIDE": 0x6F,
}


def parse_shortcut(text: str) -> tuple[int, ...]:
    parts = [part.strip().upper() for part in text.split("+")]
    if not text.strip() or any(not part for part in parts):
        raise ValueError("Enter one shortcut, for example Ctrl+Shift+S.")
    modifiers: list[int] = []
    for part in parts[:-1]:
        value = _MODIFIERS.get(part)
        if value is None or value in modifiers:
            raise ValueError("Use each modifier at most once: Ctrl, Alt, Shift, Win.")
        modifiers.append(value)
    key = parts[-1]
    if re.fullmatch(r"[A-Z0-9]", key):
        virtual_key = ord(key)
    elif re.fullmatch(r"F(?:[1-9]|1[0-9]|2[0-4])", key):
        virtual_key = 0x70 + int(key[1:]) - 1
    elif re.fullmatch(r"NUM[0-9]", key):
        virtual_key = 0x60 + int(key[3:])
    elif key in _KEYS:
        virtual_key = _KEYS[key]
    else:
        raise ValueError("Unsupported key or sequence. Use one A-Z, 0-9, F1-F24 or named key.")
    return (*modifiers, virtual_key)


def parse_macro(text: str) -> tuple[str, ...]:
    chords = tuple(part.strip() for part in text.split(","))
    if not 1 <= len(chords) <= 16:
        raise ValueError("A macro must contain 1 to 16 shortcuts.")
    for chord in chords:
        parse_shortcut(chord)
    return chords


class _MouseInput(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_int32), ("dy", ctypes.c_int32),
        ("mouse_data", ctypes.c_uint32), ("flags", ctypes.c_uint32),
        ("time", ctypes.c_uint32), ("extra_info", ctypes.c_size_t),
    ]


class _KeyboardInput(ctypes.Structure):
    _fields_ = [
        ("virtual_key", ctypes.c_uint16), ("scan_code", ctypes.c_uint16),
        ("flags", ctypes.c_uint32), ("time", ctypes.c_uint32),
        ("extra_info", ctypes.c_size_t),
    ]


class _HardwareInput(ctypes.Structure):
    _fields_ = [("message", ctypes.c_uint32), ("param_l", ctypes.c_uint16), ("param_h", ctypes.c_uint16)]


class _InputData(ctypes.Union):
    _fields_ = [("mouse", _MouseInput), ("keyboard", _KeyboardInput), ("hardware", _HardwareInput)]


class _Input(ctypes.Structure):
    _anonymous_ = ("data",)
    _fields_ = [("type", ctypes.c_uint32), ("data", _InputData)]


def _key_input(key: int, release: bool) -> _Input:
    event = _Input()
    event.type = 1
    extended = 0x0001 if (key in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E,
                                   0x5B, 0x5D, 0x6F, 0x90) or 0xA6 <= key <= 0xB7) else 0
    event.keyboard = _KeyboardInput(key, 0, extended | (0x0002 if release else 0), 0, 0)
    return event


def send_shortcut(text: str) -> None:
    keys = parse_shortcut(text)
    if sys.platform != "win32":
        raise OSError("Keyboard shortcuts require Windows.")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(_Input), ctypes.c_int]
    user32.SendInput.restype = ctypes.c_uint
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    if any(user32.GetAsyncKeyState(key) & 0x8000 for key in (0x10, 0x11, 0x12, 0x5B, 0x5C, keys[-1])):
        raise OSError("Release held modifiers and the shortcut key before trying again.")

    events = [_key_input(key, False) for key in keys] + [_key_input(key, True) for key in reversed(keys)]
    batch = (_Input * len(events))(*events)
    sent = user32.SendInput(len(events), batch, ctypes.sizeof(_Input))
    if sent == len(events):
        return
    pressed: list[int] = []
    for event in events[:sent]:
        key = event.keyboard.virtual_key
        if event.keyboard.flags & 0x0002:
            pressed.remove(key)
        else:
            pressed.append(key)
    if pressed:
        releases = (_Input * len(pressed))(*(_key_input(key, True) for key in reversed(pressed)))
        if user32.SendInput(len(releases), releases, ctypes.sizeof(_Input)) != len(releases):
            raise OSError("Windows accepted only part of the shortcut and key release also failed.")
    raise OSError("Windows accepted only part of the shortcut; input may be blocked by application privileges.")


def send_macro(text: str) -> None:
    chords = parse_macro(text)
    for index, chord in enumerate(chords):
        try:
            send_shortcut(chord)
        except OSError as exc:
            raise OSError(f"Macro stopped at shortcut {index + 1}; earlier shortcuts may have executed: {exc}") from exc
