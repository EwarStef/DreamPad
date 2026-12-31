"""Restricted Windows system folder actions."""

import os
import ctypes
from ctypes import wintypes
import logging
from pathlib import Path
import subprocess
import sys

from PySide6.QtCore import QObject, QRunnable, Signal

from .action_catalog import SYSTEM_KEY_ICONS
from .scripts import local_file
from .window_layout import WindowsDesktop

_FOLDERS = {
    "this_pc": "shell:MyComputerFolder",
    "documents": "shell:Personal",
    "downloads": "shell:Downloads",
}


def open_system_folder(target: str) -> None:
    if sys.platform != "win32":
        raise OSError("Opening Windows folders requires Windows.")
    if target not in _FOLDERS:
        raise ValueError("Unsupported Windows system folder.")
    root = os.environ.get("SystemRoot")
    if not root:
        raise OSError("SystemRoot is not set; Windows Explorer cannot be located.")
    explorer = Path(root) / "explorer.exe"
    if not explorer.is_file():
        raise OSError("Windows Explorer could not be found.")
    subprocess.Popen([str(explorer), _FOLDERS[target]], stdin=subprocess.DEVNULL, shell=False)


def open_folder(text: str) -> None:
    if sys.platform != "win32":
        raise OSError("Opening Windows folders requires Windows.")
    if not text.strip():
        raise ValueError("Select a folder.")
    folder = Path(text).expanduser()
    if not folder.is_absolute():
        raise ValueError("Select an absolute folder path.")
    folder = folder.resolve(strict=True)
    if not folder.is_dir():
        raise ValueError("The selected folder is not a directory.")
    root = os.environ.get("SystemRoot")
    if not root:
        raise OSError("SystemRoot is not set; Windows Explorer cannot be located.")
    explorer = Path(root) / "explorer.exe"
    if not explorer.is_file():
        raise OSError("Windows Explorer could not be found.")
    subprocess.Popen([str(explorer), str(folder)], stdin=subprocess.DEVNULL, shell=False)


def open_application_shortcut(text: str, profile_directory: Path) -> None:
    path = local_file(text, profile_directory, "application shortcut")
    if path.suffix.casefold() != ".lnk":
        raise ValueError("Select a Windows .lnk shortcut.")
    os.startfile(str(path))


def _shortcut_target(path: Path) -> str:
    from comtypes import COMError
    from comtypes.client import CreateObject

    try:
        shortcut = CreateObject("WScript.Shell", dynamic=True).CreateShortcut(str(path))
        target = shortcut.TargetPath
    except (COMError, OSError) as exc:
        raise OSError(f"Cannot read the Windows shortcut: {exc}") from exc
    return target if isinstance(target, str) else ""


def application_icon_source(text: str, profile_directory: Path) -> Path:
    path = local_file(text, profile_directory, "application")
    if path.suffix.casefold() == ".exe":
        return path
    if path.suffix.casefold() != ".lnk":
        raise ValueError("Select an application .exe or .lnk file.")
    target = _shortcut_target(path)
    if not target.strip():
        raise ValueError("The shortcut has no application target; choose an executable instead.")
    target_path = local_file(os.path.expandvars(target), path.parent, "shortcut target")
    if target_path.suffix.casefold() != ".exe":
        raise ValueError("The shortcut target is not an .exe; choose an executable instead.")
    return target_path


def activate_running_application(text: str, profile_directory: Path) -> bool:
    path = local_file(text, profile_directory, "application")
    if path.suffix.casefold() == ".lnk":
        target = _shortcut_target(path)
        if not target.strip() or Path(os.path.expandvars(target)).suffix.casefold() != ".exe":
            return False
        path = Path(os.path.abspath(os.path.join(path.parent, os.path.expandvars(target))))
    elif path.suffix.casefold() != ".exe":
        raise ValueError("Select an application .exe or .lnk file.")
    desktop = WindowsDesktop()
    entries, errors = desktop.enumerate(include_minimized=True)
    if errors:
        logging.getLogger(__name__).warning("Could not inspect %d desktop windows", len(errors))
    target_path = os.path.normcase(os.path.normpath(str(path)))
    for handle, window in entries:
        if os.path.normcase(os.path.normpath(window.executable)) == target_path:
            desktop.activate(handle)
            return True
    return False


def has_application_icon(path: Path) -> bool:
    if sys.platform != "win32":
        raise OSError("Application icon extraction requires Windows.")
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ExtractIconExW.argtypes = [
        wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.HICON), ctypes.POINTER(wintypes.HICON), wintypes.UINT,
    ]
    shell32.ExtractIconExW.restype = wintypes.UINT
    result = shell32.ExtractIconExW(str(path), -1, None, None, 0)
    if result == 0xFFFFFFFF:
        raise OSError(f"Cannot inspect application icons: {path}")
    return result > 0


def _audio_endpoint():
    if sys.platform != "win32":
        raise OSError("Windows volume control requires Windows.")
    try:
        from comtypes import COMError
        from pycaw.pycaw import AudioUtilities
    except ImportError as exc:
        raise OSError("Windows volume control requires the pycaw package.") from exc
    try:
        device = AudioUtilities.GetSpeakers()
        if device is None:
            raise OSError("No default Windows audio output is available.")
        return device.EndpointVolume
    except COMError as exc:
        raise OSError(f"Cannot access Windows audio output: {exc}") from exc


def get_system_volume() -> tuple[int, bool]:
    endpoint = _audio_endpoint()
    from comtypes import COMError

    try:
        return round(endpoint.GetMasterVolumeLevelScalar() * 100), bool(endpoint.GetMute())
    except COMError as exc:
        raise OSError(f"Cannot read Windows volume: {exc}") from exc


def set_system_volume(value: int) -> None:
    if type(value) is not int or not 0 <= value <= 100:
        raise ValueError("Volume must be an integer between 0 and 100.")
    endpoint = _audio_endpoint()
    from comtypes import COMError

    try:
        endpoint.SetMasterVolumeLevelScalar(value / 100, None)
        if value > 0 and endpoint.GetMute():
            endpoint.SetMute(0, None)
    except COMError as exc:
        raise OSError(f"Cannot change Windows volume: {exc}") from exc


def set_system_mute(muted: bool) -> None:
    if type(muted) is not bool:
        raise ValueError("Mute state must be a boolean.")
    endpoint = _audio_endpoint()
    from comtypes import COMError

    try:
        endpoint.SetMute(int(muted), None)
    except COMError as exc:
        raise OSError(f"Cannot change Windows mute state: {exc}") from exc


_BRIGHTNESS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$monitors = @(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightness | Where-Object Active)
$methods = @(Get-CimInstance -Namespace root/wmi -ClassName WmiMonitorBrightnessMethods | Where-Object Active)
if ($monitors.Count -eq 0) { throw 'No WMI brightness-controlled display is available.' }
$changed = 0
foreach ($monitor in $monitors) {
    $method = @($methods | Where-Object { $_.InstanceName -eq $monitor.InstanceName })
    if ($method.Count -ne 1) { throw 'Cannot uniquely identify the display brightness control.' }
    $levels = @($monitor.Level | Sort-Object -Unique)
    if ($levels.Count -eq 0) { throw 'Display reported no supported brightness levels.' }
    if ($direction -eq 'up') {
        $target = [Math]::Min(100, [int]$monitor.CurrentBrightness + 10)
        $candidate = @($levels | Where-Object { $_ -ge $target } | Select-Object -First 1)
        if ($candidate.Count -eq 0) { $candidate = @($levels | Select-Object -Last 1) }
    } else {
        $target = [Math]::Max(0, [int]$monitor.CurrentBrightness - 10)
        $candidate = @($levels | Where-Object { $_ -le $target } | Select-Object -Last 1)
        if ($candidate.Count -eq 0) { $candidate = @($levels | Select-Object -First 1) }
    }
    $result = Invoke-CimMethod -InputObject $method[0] -MethodName WmiSetBrightness -Arguments @{
        Timeout = [uint32]0; Brightness = [byte]$candidate[0]
    }
    if ($result.ReturnValue -ne 0) { throw "Brightness change failed: $($result.ReturnValue)" }
    $changed++
}
Write-Output "Brightness updated on $changed display(s)."
"""


def change_brightness(increase: bool) -> str:
    if sys.platform != "win32":
        raise OSError("Brightness control requires Windows.")
    root = os.environ.get("SystemRoot")
    if not root:
        raise OSError("SystemRoot is not set; Windows PowerShell cannot be located.")
    executable = Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if not executable.is_file():
        raise OSError("Windows PowerShell could not be found.")
    try:
        result = subprocess.run(
            [str(executable), "-NoProfile", "-NonInteractive", "-Command",
             f"$direction = '{'up' if increase else 'down'}'\n" + _BRIGHTNESS_SCRIPT],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=10, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        raise OSError("Brightness control timed out; some displays may already have changed.") from exc
    if result.returncode:
        raise OSError(f"Brightness control failed: {result.stderr.strip()[:500] or 'unknown error'}. "
                      "Some displays may already have changed.")
    message = result.stdout.strip()
    if not message:
        raise OSError("Brightness control returned no result.")
    return message


def change_microphone_mute(mode: str) -> str:
    if mode not in ("toggle", "mute", "unmute"):
        raise ValueError("Invalid microphone mute action.")
    if sys.platform != "win32":
        raise OSError("Microphone control requires Windows.")
    try:
        import comtypes
        from comtypes import COMError
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    except ImportError as exc:
        raise OSError("Microphone control requires the pycaw package.") from exc
    try:
        comtypes.CoInitialize()
        try:
            device = AudioUtilities.GetMicrophone()
            if device is None:
                raise OSError("No default Windows microphone is available.")
            interface = device.Activate(IAudioEndpointVolume._iid_, comtypes.CLSCTX_ALL, None)
            endpoint = interface.QueryInterface(IAudioEndpointVolume)
            muted = not bool(endpoint.GetMute()) if mode == "toggle" else mode == "mute"
            endpoint.SetMute(int(muted), None)
        finally:
            comtypes.CoUninitialize()
    except COMError as exc:
        raise OSError(f"Cannot change microphone mute: {exc}") from exc
    return "Microphone muted." if muted else "Microphone unmuted."


def execute_system_key(shortcut: str) -> str:
    key = shortcut.strip().casefold()
    if key not in SYSTEM_KEY_ICONS:
        raise ValueError("Unsupported system keyboard action.")
    if key in ("brightnessup", "brightnessdown"):
        return change_brightness(key == "brightnessup")
    mode = {"microphonetoggle": "toggle", "microphonemute": "mute", "microphoneunmute": "unmute"}[key]
    return change_microphone_mute(mode)


class SystemKeySignals(QObject):
    finished = Signal(str, str)


class SystemKeyOperation(QRunnable):
    def __init__(self, shortcut: str, signals: SystemKeySignals) -> None:
        super().__init__()
        self.shortcut = shortcut
        self.signals = signals

    def run(self) -> None:
        try:
            message = execute_system_key(self.shortcut)
        except (OSError, ValueError) as exc:
            logging.getLogger(__name__).warning("System keyboard action failed: %s", exc)
            self.signals.finished.emit("", str(exc))
        else:
            self.signals.finished.emit(message, "")
