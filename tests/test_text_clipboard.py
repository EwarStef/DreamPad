import ctypes
from contextlib import nullcontext
from dataclasses import replace
import importlib.util
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from dreampad.integration import load_state
from dreampad.plugin_package import read_package


ROOT = Path(__file__).parent.parent


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_clipboard_package_has_action_icon_and_dependencies():
    builder = load_module("clipboard_builder", ROOT / "marketplace" / "build_text_clipboard_package.py")
    package = read_package(builder.build_text_clipboard_package())
    assert (package.identifier, package.version, package.kind) == ("dreampad.text-clipboard", "1.0.0", "action")
    assert package.actions[0].button.script_path == "assets/text_clipboard.py"
    assert package.files["assets/text-clipboard.png"].startswith(b"\x89PNG\r\n\x1a\n")
    assert package.files["assets/shortcuts.py"] == (ROOT / "desktop" / "dreampad" / "shortcuts.py").read_bytes()
    assert b'"storage"' in package.files["NOTICE.txt"]


def test_clipboard_slots_copy_paste_clear_and_mode_changes(tmp_path, monkeypatch, capsys):
    module = load_module("clipboard_example", ROOT / "examples" / "integrations" / "text_clipboard.py")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    copied = iter(["Pierwszy tekst", "Drugi tekst", "Nowy tekst", "Trwały tekst"])
    pasted = []

    class FakeClipboard:
        def copy(self):
            return next(copied)

        def paste(self, text):
            pasted.append(text)

        def close(self):
            pass

    monkeypatch.setattr(module, "Clipboard", FakeClipboard)

    def invoke(state=None, event="press"):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({
            "version": 1, "event": event, "state": state or {}, "session_storage_supported": True,
        })))
        module.main()
        return json.loads(capsys.readouterr().out)

    first = invoke()
    second = invoke()
    assert first["state"] == {"storage": "session", "text": "Pierwszy tekst"}
    assert second["state"]["text"] == "Drugi tekst"
    assert first["state_storage"] == second["state_storage"] == "session"
    assert invoke(first["state"])["state"] == first["state"]
    assert invoke(second["state"])["state"] == second["state"]
    assert pasted == ["Pierwszy tekst", "Drugi tekst"]
    cleared = invoke(first["state"], "long_press")
    assert cleared["badge"] == "EMPTY" and cleared["state"] == {"storage": "session"}
    assert invoke(cleared["state"])["state"]["text"] == "Nowy tekst"

    config = tmp_path / "DreamPad" / "TextClipboard" / "config.json"
    config.write_text('{"schema_version": 1, "storage": "persistent"}', encoding="utf-8")
    persistent = invoke(second["state"])
    assert persistent["state"] == {"storage": "persistent", "text": "Trwały tekst"}
    assert persistent["state_storage"] == "persistent"
    invoke(persistent["state"])
    assert pasted[-1] == "Trwały tekst"
    reset = invoke(persistent["state"], "long_press")
    assert reset["state_storage"] == "persistent" and reset["state"] == {"storage": "persistent"}


def test_session_mode_refuses_old_dreamapp_and_invalid_config(tmp_path, monkeypatch):
    module = load_module("clipboard_config", ROOT / "examples" / "integrations" / "text_clipboard.py")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"version":1,"event":"press","state":{}}'))
    with pytest.raises(OSError, match="updated DreamApp"):
        module.main()
    config = tmp_path / "DreamPad" / "TextClipboard" / "config.json"
    config.write_text('{"schema_version":1,"storage":"invalid"}', encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid text clipboard configuration"):
        module.storage_mode()


def test_failed_copy_is_reported_without_using_old_clipboard(tmp_path, monkeypatch, capsys):
    module = load_module("clipboard_error", ROOT / "examples" / "integrations" / "text_clipboard.py")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    class FakeClipboard:
        def copy(self):
            raise OSError("Copy failed: select text.")

        def close(self):
            pass

    monkeypatch.setattr(module, "Clipboard", FakeClipboard)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({
        "version": 1, "event": "press", "state": {"storage": "persistent", "text": "old"},
        "session_storage_supported": True,
    })))
    module.main()
    response = json.loads(capsys.readouterr().out)
    assert response["badge"] == "ERROR"
    assert response["state"] == {"storage": "session"}
    assert "select text" in response["message"]


def test_oversized_copy_is_not_saved(tmp_path, monkeypatch, capsys):
    module = load_module("clipboard_oversized", ROOT / "examples" / "integrations" / "text_clipboard.py")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    class FakeClipboard:
        def copy(self):
            return "A" * module.MAX_STATE_BYTES

        def close(self):
            pass

    monkeypatch.setattr(module, "Clipboard", FakeClipboard)
    monkeypatch.setattr(sys, "stdin", io.StringIO(
        '{"version":1,"event":"press","state":{},"session_storage_supported":true}'
    ))
    module.main()
    response = json.loads(capsys.readouterr().out)
    assert response["badge"] == "ERROR"
    assert response["state"] == {"storage": "session"}
    assert "limit" in response["message"]


def test_win32_clipboard_transfers_unicode_text_without_reusing_old_selection(monkeypatch):
    module = load_module("clipboard_native", ROOT / "examples" / "integrations" / "text_clipboard.py")
    source = "Zażółć 😀\r\ntekst"
    source_buffer = ctypes.create_string_buffer((source + "\0").encode("utf-16-le"))
    allocated = []
    sent = []
    sequence = iter((1, 2))
    user = SimpleNamespace(
        GetForegroundWindow=lambda: 11,
        GetClipboardSequenceNumber=lambda: next(sequence),
        IsClipboardFormatAvailable=lambda _format: True,
        GetClipboardData=lambda _format: 1,
        EmptyClipboard=lambda: True,
        SetClipboardData=lambda _format, handle: handle,
    )

    def allocate(_flags, size):
        allocated.append(ctypes.create_string_buffer(size))
        return 2

    kernel = SimpleNamespace(
        GlobalSize=lambda _handle: len(source_buffer.raw) - 1,
        GlobalAlloc=allocate,
        GlobalLock=lambda handle: ctypes.addressof(source_buffer if handle == 1 else allocated[-1]),
        GlobalUnlock=lambda _handle: True,
        GlobalFree=lambda _handle: None,
    )
    clipboard = module.Clipboard.__new__(module.Clipboard)
    clipboard.user, clipboard.kernel = user, kernel
    clipboard.serialized = nullcontext
    clipboard.opened = nullcontext
    monkeypatch.setattr(module, "send_shortcut", sent.append)

    assert clipboard.copy() == source
    clipboard.paste(source)
    assert allocated[-1].raw == (source + "\0").encode("utf-16-le")
    assert sent == ["Ctrl+C", "Ctrl+V"]


def test_copy_with_unchanged_clipboard_does_not_read_old_text(monkeypatch):
    module = load_module("clipboard_no_selection", ROOT / "examples" / "integrations" / "text_clipboard.py")
    clipboard = module.Clipboard.__new__(module.Clipboard)
    clipboard.user = SimpleNamespace(GetForegroundWindow=lambda: 11, GetClipboardSequenceNumber=lambda: 1)
    clipboard.serialized = nullcontext
    clipboard.opened = lambda: pytest.fail("The old clipboard must not be read.")
    monkeypatch.setattr(module, "send_shortcut", lambda _chord: None)
    times = iter((0.0, 3.0))
    monkeypatch.setattr(module.time, "monotonic", lambda: next(times))
    with pytest.raises(OSError, match="select text"):
        clipboard.copy()


def test_real_integration_job_negotiates_session_storage(tmp_path):
    from PySide6.QtCore import QEventLoop, QTimer
    from dreampad.integration import IntegrationJob

    app = QApplication.instance() or QApplication([])
    script = tmp_path / "session.py"
    script.write_text(
        "import json, sys\n"
        "request = json.load(sys.stdin)\n"
        "print(json.dumps({'state': {'supported': request.get('session_storage_supported')}, "
        "'state_storage': 'session', 'badge': 'READY'}))\n",
        encoding="utf-8",
    )
    job = IntegrationJob(str(script), tmp_path, "press", {})
    loop = QEventLoop()
    result = []
    job.finished.connect(lambda response, error: (result.append((response, error)), loop.quit()))
    QTimer.singleShot(10000, loop.quit)
    job.start()
    loop.exec()
    assert result == [({"state": {"supported": True}, "state_storage": "session", "badge": "READY"}, "")]
    app.processEvents()


def test_installed_clipboard_clear_runs_as_real_integration(tmp_path, monkeypatch):
    from PySide6.QtCore import QEventLoop, QTimer
    from dreampad.integration import IntegrationJob
    from dreampad.plugin_install import install_package, installed_actions

    builder = load_module("clipboard_installed_builder", ROOT / "marketplace" / "build_text_clipboard_package.py")
    profile_path = tmp_path / "profiles.json"
    install_package(builder.build_text_clipboard_package(), [], profile_path)
    script = installed_actions(profile_path)[0].button.script_path
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    app = QApplication.instance() or QApplication([])
    job = IntegrationJob(script, tmp_path, "long_press", {"storage": "session", "text": "old"})
    loop = QEventLoop()
    result = []
    job.finished.connect(lambda response, error: (result.append((response, error)), loop.quit()))
    QTimer.singleShot(10000, loop.quit)
    job.start()
    loop.exec()
    assert result and not result[0][1]
    assert result[0][0]["state"] == {"storage": "session"}
    assert result[0][0]["badge"] == "EMPTY" and result[0][0]["state_storage"] == "session"
    app.processEvents()


def test_session_state_stays_in_memory_per_button(tmp_path, monkeypatch):
    from dreampad.app import MainWindow
    from dreampad.integration import save_state
    from dreampad.profiles import Button

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(MainWindow, "try_auto_connect_usb", lambda _self: None)
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_usb_timer.stop()
    button = Button("clipboard-one", "Clipboard", action_type="integration", script_path="clipboard.py")
    second = replace(button, id="clipboard-two")
    profile = replace(window.profiles[1], buttons=(button, second))
    window.profiles[1] = profile
    calls = []

    class Job:
        def __init__(self, path, _base, event, state, _parent):
            self.script_path = path
            self.state = state
            self.finished = SimpleNamespace(connect=lambda _fn: None)
            calls.append((event, state))

        def start(self):
            pass

        def deleteLater(self):
            pass

    monkeypatch.setattr("dreampad.app.IntegrationJob", Job)
    window.device_probe.capabilities = frozenset({"tile-state-v1", "tile-long-v1"})
    window.device_probe.long_press_subscribed = True
    save_state(window.integration_path, profile.id, button.id,
               {"storage": "persistent", "text": "old private text"}, "READY")
    window.run_integration_action(profile.id, button, False)
    job = window._integration_jobs[(profile.id, button.id)]
    response = {"state": {"storage": "session", "text": "private text"},
                "state_storage": "session", "badge": "READY", "message": "Copied"}
    window.on_integration_finished((profile.id, button.id), job, response, "")
    assert load_state(window.integration_path, profile.id, button.id) == ({}, "EMPTY")
    assert "private text" not in window.integration_path.read_text(encoding="utf-8")
    window.run_integration_action(profile.id, second, False)
    assert calls[-1] == ("press", {})
    window.run_integration_action(profile.id, button, False)
    assert calls[-1] == ("press", response["state"])
    job = window._integration_jobs[(profile.id, button.id)]
    window.on_integration_finished((profile.id, button.id), job, {
        "state": {"storage": "session"}, "state_storage": "session", "badge": "EMPTY",
    }, "")
    assert "text" not in window._integration_session_states[(profile.id, button.id)][1]
    window.close()
    app.processEvents()
    restarted = MainWindow(tmp_path / "profiles.json")
    restarted.timer.stop()
    restarted.auto_usb_timer.stop()
    assert restarted._integration_session_states == {}
    assert load_state(restarted.integration_path, profile.id, button.id) == ({}, "EMPTY")
    restarted.close()
    app.processEvents()


def test_clipboard_action_works_across_profiles_but_other_integrations_do_not(tmp_path, monkeypatch):
    from dreampad.app import MainWindow
    from dreampad.device_probe import DeviceProbe
    from dreampad.plugin_install import install_package, installed_actions
    from test_device_probe import FakePort

    builder = load_module("clipboard_foreground_builder", ROOT / "marketplace" / "build_text_clipboard_package.py")
    profile_path = tmp_path / "profiles.json"
    install_package(builder.build_text_clipboard_package(), [], profile_path)
    button = installed_actions(profile_path)[0].button
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(MainWindow, "try_auto_connect_usb", lambda _self: None)
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "other.exe")
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    window = MainWindow(profile_path)
    window.timer.stop()
    window.auto_usb_timer.stop()
    port.opened = True
    window.device_probe.connected = True
    window.device_probe.capabilities = frozenset({"tile-press-v1"})
    calls = []
    monkeypatch.setattr(window, "run_integration_action", lambda *args: calls.append(args))
    profile = window.profiles[1]

    window.execute_device_button(profile, button, "a" * 32)
    assert not calls
    window.enable_actions.setChecked(True)
    window.execute_device_button(profile, button, "a" * 32)
    assert calls == [(profile.id, button, False)]
    window.execute_device_button(profile, replace(button, script_path=str(tmp_path / "other.py")), "a" * 32)
    assert len(calls) == 1
    assert "not active" in window.button_event_status.text()
    window.close()
    app.processEvents()
