import sys
import subprocess
import os
from pathlib import Path

import pytest

from dreampad import windows_actions


@pytest.mark.parametrize(("target", "shell_path"), [
    ("this_pc", "shell:MyComputerFolder"),
    ("documents", "shell:Personal"),
    ("downloads", "shell:Downloads"),
])
def test_open_system_folder_uses_restricted_windows_shell_target(tmp_path, monkeypatch, target, shell_path):
    explorer = tmp_path / "explorer.exe"
    explorer.touch()
    launched = []
    monkeypatch.setattr(windows_actions.sys, "platform", "win32")
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    monkeypatch.setattr(windows_actions.subprocess, "Popen", lambda command, **kwargs: launched.append((command, kwargs)))
    windows_actions.open_system_folder(target)
    assert launched == [([str(explorer), shell_path], {"stdin": windows_actions.subprocess.DEVNULL, "shell": False})]
    with pytest.raises(ValueError):
        windows_actions.open_system_folder("shell:untrusted")


def test_open_selected_folder_and_shortcut(tmp_path, monkeypatch):
    explorer = tmp_path / "explorer.exe"
    explorer.touch()
    folder = tmp_path / "Folder with spaces"
    folder.mkdir()
    shortcut = tmp_path / "Application.lnk"
    shortcut.touch()
    launched = []
    opened = []
    monkeypatch.setattr(windows_actions.sys, "platform", "win32")
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    monkeypatch.setattr(windows_actions.subprocess, "Popen", lambda command, **kwargs: launched.append((command, kwargs)))
    monkeypatch.setattr(windows_actions.os, "startfile", opened.append)
    windows_actions.open_folder(str(folder))
    assert launched == [([str(explorer), str(folder)], {"stdin": subprocess.DEVNULL, "shell": False})]
    windows_actions.open_application_shortcut(shortcut.name, tmp_path)
    assert opened == [str(shortcut)]
    with pytest.raises(ValueError):
        windows_actions.open_folder("relative")
    with pytest.raises(ValueError):
        windows_actions.open_folder(str(explorer))
    with pytest.raises(ValueError):
        windows_actions.open_application_shortcut(str(explorer), tmp_path)


def test_running_application_matches_full_executable_path_and_restores_first_window(tmp_path, monkeypatch):
    from types import SimpleNamespace

    executable = tmp_path / "Program.exe"
    executable.touch()
    restored = []

    class Desktop:
        def enumerate(self, include_minimized=False):
            assert include_minimized
            return [(1, SimpleNamespace(executable=str(tmp_path / "other" / "Program.exe"))),
                    (2, SimpleNamespace(executable=str(executable).upper())),
                    (3, SimpleNamespace(executable=str(executable)))], []

        def activate(self, handle):
            restored.append(handle)

    monkeypatch.setattr(windows_actions, "WindowsDesktop", Desktop)
    assert windows_actions.activate_running_application(executable.name, tmp_path)
    assert restored == [2]


def test_running_application_resolves_shortcut_and_falls_back_when_no_window(tmp_path, monkeypatch):
    from types import SimpleNamespace

    executable = tmp_path / "Program.exe"
    executable.touch()
    shortcut = tmp_path / "Program.lnk"
    shortcut.touch()
    calls = []
    entries = []

    class Desktop:
        def enumerate(self, include_minimized=False):
            assert include_minimized
            calls.append("enumerate")
            return entries, []

        def activate(self, handle):
            calls.append(handle)

    monkeypatch.setattr(windows_actions, "WindowsDesktop", Desktop)
    monkeypatch.setattr(windows_actions, "_shortcut_target", lambda path: executable.name)
    assert not windows_actions.activate_running_application(shortcut.name, tmp_path)
    assert calls == ["enumerate"]
    entries.append((7, SimpleNamespace(executable=str(executable))))
    assert windows_actions.activate_running_application(shortcut.name, tmp_path)
    assert calls == ["enumerate", "enumerate", 7]
    monkeypatch.setattr(windows_actions, "_shortcut_target", lambda path: "")
    assert not windows_actions.activate_running_application(shortcut.name, tmp_path)
    assert calls == ["enumerate", "enumerate", 7]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows shortcut files require Windows")
def test_application_icon_source_resolves_shortcut_target(tmp_path):
    from comtypes.client import CreateObject

    shortcut = tmp_path / "Application.lnk"
    link = CreateObject("WScript.Shell", dynamic=True).CreateShortcut(str(shortcut))
    link.TargetPath = sys.executable
    link.Arguments = "--example"
    link.Save()
    assert windows_actions.application_icon_source(str(shortcut), tmp_path) == windows_actions.local_file(
        sys.executable, tmp_path, "application"
    )
    assert windows_actions.application_icon_source(sys.executable, tmp_path).suffix.casefold() == ".exe"
    missing = tmp_path / "missing.lnk"
    with pytest.raises(OSError):
        windows_actions.application_icon_source(str(missing), tmp_path)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Core Audio is only available on Windows")
def test_volume_reads_output_and_unmutes_only_when_raised(monkeypatch):
    class Endpoint:
        def __init__(self):
            self.level = 0.35
            self.muted = True

        def GetMasterVolumeLevelScalar(self):
            return self.level

        def GetMute(self):
            return self.muted

        def SetMasterVolumeLevelScalar(self, value, context):
            assert context is None
            self.level = value

        def SetMute(self, value, context):
            assert context is None
            self.muted = bool(value)

    endpoint = Endpoint()
    monkeypatch.setattr(windows_actions, "_audio_endpoint", lambda: endpoint)
    assert windows_actions.get_system_volume() == (35, True)
    windows_actions.set_system_volume(0)
    assert endpoint.muted
    windows_actions.set_system_volume(65)
    assert endpoint.level == 0.65 and not endpoint.muted
    windows_actions.set_system_mute(True)
    assert endpoint.level == 0.65 and endpoint.muted
    windows_actions.set_system_mute(False)
    assert endpoint.level == 0.65 and not endpoint.muted
    with pytest.raises(ValueError):
        windows_actions.set_system_volume(101)
    with pytest.raises(ValueError):
        windows_actions.set_system_mute(1)


def test_brightness_uses_bounded_system_process_and_reports_failures(tmp_path, monkeypatch):
    executable = tmp_path / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    executable.parent.mkdir(parents=True)
    executable.touch()
    monkeypatch.setattr(windows_actions.sys, "platform", "win32")
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    monkeypatch.setattr(windows_actions.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, "Brightness updated on 1 display(s).\n", "")

    monkeypatch.setattr(windows_actions.subprocess, "run", run)
    assert "1 display" in windows_actions.change_brightness(True)
    assert "$direction = 'up'" in calls[0][0][-1]
    assert calls[0][1]["timeout"] == 10 and calls[0][1]["stdin"] == subprocess.DEVNULL
    monkeypatch.setattr(windows_actions.subprocess, "run", lambda command, **kwargs:
                        subprocess.CompletedProcess(command, 1, "", "unsupported display"))
    with pytest.raises(OSError, match="unsupported display"):
        windows_actions.change_brightness(False)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell is only available on Windows")
@pytest.mark.parametrize(("direction", "current", "expected"), [
    ("up", 35, 45), ("down", 35, 25), ("up", 99, 100), ("down", 3, 0),
])
def test_brightness_script_selects_supported_step_without_touching_displays(direction, current, expected):
    script = f"""
    function Get-CimInstance {{
        param($Namespace, $ClassName)
        if ($ClassName -eq 'WmiMonitorBrightness') {{
            [pscustomobject]@{{ Active = $true; InstanceName = 'mock'; CurrentBrightness = {current}; Level = @(0..100) }}
        }} else {{ [pscustomobject]@{{ Active = $true; InstanceName = 'mock' }} }}
    }}
    function Invoke-CimMethod {{
        param($InputObject, $MethodName, $Arguments)
        if ($Arguments.Brightness -ne {expected}) {{ throw 'wrong brightness' }}
        [pscustomobject]@{{ ReturnValue = 0 }}
    }}
    $direction = '{direction}'
    """ + windows_actions._BRIGHTNESS_SCRIPT
    result = subprocess.run(
        [str(Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"),
         "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert "1 display(s)" in result.stdout


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Core Audio is only available on Windows")
def test_microphone_mute_actions_control_capture_not_speaker(monkeypatch):
    import comtypes
    from pycaw.pycaw import AudioUtilities

    class Endpoint:
        muted = False

        def GetMute(self):
            return self.muted

        def SetMute(self, value, context):
            assert context is None
            self.muted = bool(value)

        def QueryInterface(self, _interface):
            return self

        def Activate(self, *_args):
            return self

    endpoint = Endpoint()
    initialized = []
    monkeypatch.setattr(comtypes, "CoInitialize", lambda: initialized.append("init"))
    monkeypatch.setattr(comtypes, "CoUninitialize", lambda: initialized.append("end"))
    monkeypatch.setattr(AudioUtilities, "GetMicrophone", lambda: endpoint)
    assert windows_actions.change_microphone_mute("toggle") == "Microphone muted."
    assert endpoint.muted
    assert windows_actions.change_microphone_mute("unmute") == "Microphone unmuted."
    assert not endpoint.muted
    windows_actions.change_microphone_mute("mute")
    assert endpoint.muted and initialized == ["init", "end"] * 3


@pytest.mark.parametrize(("shortcut", "expected"), [
    ("BrightnessUp", ("brightness", True)), ("brightnessdown", ("brightness", False)),
    ("MicrophoneToggle", ("microphone", "toggle")), ("MicrophoneMute", ("microphone", "mute")),
    ("MicrophoneUnmute", ("microphone", "unmute")),
])
def test_system_key_dispatch(monkeypatch, shortcut, expected):
    monkeypatch.setattr(windows_actions, "change_brightness", lambda value: ("brightness", value))
    monkeypatch.setattr(windows_actions, "change_microphone_mute", lambda mode: ("microphone", mode))
    assert windows_actions.execute_system_key(shortcut) == expected


def test_system_key_worker_reports_errors_and_completion(monkeypatch):
    results = []
    signals = windows_actions.SystemKeySignals()
    signals.finished.connect(lambda message, error: results.append((message, error)))
    monkeypatch.setattr(windows_actions, "execute_system_key", lambda _key: "Done")
    windows_actions.SystemKeyOperation("BrightnessUp", signals).run()
    assert results == [("Done", "")]

    def fail(_key):
        raise OSError("no display")

    monkeypatch.setattr(windows_actions, "execute_system_key", fail)
    windows_actions.SystemKeyOperation("BrightnessUp", signals).run()
    assert results[-1] == ("", "no display")
