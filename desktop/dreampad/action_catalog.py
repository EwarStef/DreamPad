"""Built-in actions available to button editors and executors."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ActionDefinition:
    identifier: str
    category: str
    name: str


BUILTIN_ACTIONS = (
    ActionDefinition("shortcut", "Keyboard", "Shortcut"),
    ActionDefinition("macro", "Keyboard", "Macro"),
    ActionDefinition("script", "Automation", "Script"),
    ActionDefinition("integration", "Automation", "Integration script"),
    ActionDefinition("clock", "Widgets", "Clock"),
    ActionDefinition("application", "System", "Application"),
    ActionDefinition("folder", "System", "Folder"),
    ActionDefinition("window_layout", "System", "Window layout"),
    ActionDefinition("website", "Internet", "Open website"),
    ActionDefinition("navigate", "Navigation", "Open profile page"),
)

# Values are persisted in the existing shortcut field.
KEYBOARD_PRESETS = (
    ("Media / Volume up", "VolumeUp"), ("Media / Volume down", "VolumeDown"),
    ("Media / Mute speakers", "VolumeMute"), ("Media / Play or pause", "MediaPlayPause"),
    ("Media / Stop", "MediaStop"), ("Media / Next track", "MediaNext"),
    ("Media / Previous track", "MediaPrevious"), ("Media / Open media player", "LaunchMedia"),
    ("System / Brightness up", "BrightnessUp"), ("System / Brightness down", "BrightnessDown"),
    ("System / Toggle microphone mute", "MicrophoneToggle"),
    ("System / Mute microphone", "MicrophoneMute"), ("System / Unmute microphone", "MicrophoneUnmute"),
    ("Browser / Back", "BrowserBack"), ("Browser / Forward", "BrowserForward"),
    ("Browser / Refresh", "BrowserRefresh"), ("Browser / Stop", "BrowserStop"),
    ("Browser / Search", "BrowserSearch"), ("Browser / Favorites", "BrowserFavorites"),
    ("Browser / Home", "BrowserHome"), ("Launch / Mail", "LaunchMail"),
    ("Launch / Application 1", "LaunchApp1"), ("Launch / Application 2", "LaunchApp2"),
    ("Editing / Copy", "Ctrl+C"), ("Editing / Paste", "Ctrl+V"), ("Editing / Cut", "Ctrl+X"),
    ("Editing / Undo", "Ctrl+Z"), ("Editing / Redo", "Ctrl+Y"), ("Editing / Save", "Ctrl+S"),
    ("Editing / Save as", "Ctrl+Shift+S"), ("Editing / Print", "Ctrl+P"),
    ("Editing / Find", "Ctrl+F"), ("Editing / Select all", "Ctrl+A"),
    ("Editing / Open", "Ctrl+O"), ("Editing / New", "Ctrl+N"),
    ("Windows / File Explorer", "Win+E"), ("Windows / Lock", "Win+L"),
    ("Windows / Settings", "Win+I"), ("Windows / Close window", "Alt+F4"),
    *((f"Key / {key}", key) for key in (
        "Backspace", "Tab", "Enter", "Esc", "Space", "PageUp", "PageDown", "End", "Home",
        "Left", "Up", "Right", "Down", "Insert", "Delete", "PrintScreen", "CapsLock",
        "NumLock", "ScrollLock", "Pause", "Apps", "NumMultiply", "NumAdd",
        "NumSubtract", "NumDecimal", "NumDivide",
    )),
    *((f"Key / F{number}", f"F{number}") for number in range(1, 25)),
    *((f"Keypad / {number}", f"Num{number}") for number in range(10)),
    *((f"Key / {char}", char) for char in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"),
)

SYSTEM_KEY_ICONS = {
    "brightnessup": "brightness-up", "brightnessdown": "brightness-down",
    "microphonetoggle": "microphone", "microphonemute": "microphone-mute",
    "microphoneunmute": "microphone",
}
