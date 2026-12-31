import ctypes

import pytest

from dreampad import shortcuts


@pytest.mark.parametrize(("name", "key"), [
    ("VolumeMute", 0xAD), ("VolumeDown", 0xAE), ("VolumeUp", 0xAF),
    ("MediaNext", 0xB0), ("MediaPrevious", 0xB1), ("MediaStop", 0xB2),
    ("MediaPlayPause", 0xB3),
])
def test_media_shortcuts_are_extended_media_keys(name, key):
    assert shortcuts.parse_shortcut(name) == (key,)
    assert shortcuts._key_input(key, False).keyboard.flags & 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [("Ctrl+Shift+S", (0x11, 0x10, 0x53)), ("F12", (0x7B,)), ("alt+left", (0x12, 0x25))],
)
def test_parse_supported_shortcuts(text, expected):
    assert shortcuts.parse_shortcut(text) == expected


@pytest.mark.parametrize("text", ["", "Ctrl+", "Ctrl+Ctrl+F", "Ctrl+F, G", "F25", "Ctrl+Unknown"])
def test_reject_invalid_or_multiple_shortcuts(text):
    with pytest.raises(ValueError):
        shortcuts.parse_shortcut(text)


def test_macro_validates_every_chord_before_sending(monkeypatch):
    sent = []
    monkeypatch.setattr(shortcuts, "send_shortcut", sent.append)
    with pytest.raises(ValueError):
        shortcuts.send_macro("Ctrl+F, unsupported")
    assert sent == []
    shortcuts.send_macro("V, F")
    assert sent == ["V", "F"]
    with pytest.raises(ValueError):
        shortcuts.parse_macro(",".join(["A"] * 17))


def test_macro_surfaces_partial_execution(monkeypatch):
    def send(text):
        if text == "F":
            raise OSError("blocked")

    monkeypatch.setattr(shortcuts, "send_shortcut", send)
    with pytest.raises(OSError, match="earlier shortcuts may have executed"):
        shortcuts.send_macro("V, F")


def test_windows_send_input_sequences_and_releases_partial_input(monkeypatch):
    class Function:
        def __init__(self, func):
            self.func = func

        def __call__(self, *args):
            return self.func(*args)

    class User32:
        def __init__(self):
            self.calls = []
            self.SendInput = Function(self.send)
            self.GetAsyncKeyState = Function(lambda _key: 0)

        def send(self, count, events, size):
            assert size == ctypes.sizeof(shortcuts._Input)
            self.calls.append([(event.keyboard.virtual_key, event.keyboard.flags) for event in events])
            return 1 if len(self.calls) == 1 else count

    user32 = User32()
    monkeypatch.setattr(shortcuts.sys, "platform", "win32")
    monkeypatch.setattr(shortcuts.ctypes, "WinDLL", lambda *_args, **_kwargs: user32, raising=False)
    with pytest.raises(OSError, match="only part"):
        shortcuts.send_shortcut("Ctrl+Left")
    assert user32.calls == [
        [(0x11, 0), (0x25, 1), (0x25, 3), (0x11, 2)],
        [(0x11, 2)],
    ]


@pytest.mark.parametrize(("name", "key", "extended"), [
    ("BrowserBack", 0xA6, True), ("BrowserHome", 0xAC, True),
    ("LaunchMail", 0xB4, True), ("LaunchApp2", 0xB7, True),
    ("F24", 0x87, False), ("Num5", 0x65, False), ("NumDivide", 0x6F, True),
])
def test_additional_keyboard_keys(name, key, extended):
    assert shortcuts.parse_shortcut(name) == (key,)
    assert bool(shortcuts._key_input(key, False).keyboard.flags & 1) == extended


def test_every_keyboard_preset_is_supported_or_a_system_action():
    from dreampad.action_catalog import KEYBOARD_PRESETS, SYSTEM_KEY_ICONS
    for _, shortcut in KEYBOARD_PRESETS:
        if shortcut.casefold() not in SYSTEM_KEY_ICONS:
            assert shortcuts.parse_shortcut(shortcut)
