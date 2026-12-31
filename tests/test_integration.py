import importlib.util
import io
import json
import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from dreampad.integration import IntegrationJob, load_icon, load_state, load_text, save_state


def load_admin_panel():
    path = Path(__file__).parent.parent / "examples" / "integrations" / "admin_panel.py"
    spec = importlib.util.spec_from_file_location("admin_panel_example", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("config", [
    {"host": "example.com,MAP *", "address": "192.168.1.5", "port": 443},
    {"host": "example.com", "address": "8.8.8.8", "port": 443},
    {"host": "example.com", "address": "127.0.0.1", "port": 443},
    {"host": "example.com", "address": "192.168.1.5", "port": True},
])
def test_admin_panel_rejects_unsafe_configuration(tmp_path, config):
    module = load_admin_panel()
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    with pytest.raises(ValueError):
        module.load_config(path)


def test_admin_panel_checks_endpoint_before_launching_isolated_edge(tmp_path, monkeypatch, capsys):
    module = load_admin_panel()
    root = tmp_path / "DreamPad" / "AdminPanel"
    root.mkdir(parents=True)
    (root / "config.json").write_text(json.dumps({
        "host": "example.com", "address": "192.168.1.5", "port": 18763,
    }), encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"version":1,"event":"press","state":{}}'))
    calls = []
    monkeypatch.setattr(module, "find_edge", lambda: Path("msedge.exe"))
    monkeypatch.setattr(module, "verify_endpoint", lambda *args: calls.append(("verify", args)))
    monkeypatch.setattr(module.subprocess, "Popen", lambda command, **kwargs: calls.append(("launch", command)))

    module.main()

    assert calls[0] == ("verify", ("example.com", "192.168.1.5", 18763))
    command = calls[1][1]
    assert "--host-resolver-rules=MAP example.com 192.168.1.5" in command
    assert any(arg.startswith("--user-data-dir=") for arg in command)
    assert command[-1] == "https://example.com:18763/admin/"
    assert json.loads(capsys.readouterr().out)["badge"] == "READY"


def test_admin_panel_does_not_launch_when_tls_check_fails(tmp_path, monkeypatch):
    module = load_admin_panel()
    root = tmp_path / "DreamPad" / "AdminPanel"
    root.mkdir(parents=True)
    (root / "config.json").write_text(json.dumps({
        "host": "example.com", "address": "192.168.1.5", "port": 443,
    }), encoding="utf-8")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"version":1,"event":"press","state":{}}'))
    monkeypatch.setattr(module, "find_edge", lambda: Path("msedge.exe"))
    def reject(*args):
        raise module.ssl.SSLCertVerificationError("untrusted certificate")
    monkeypatch.setattr(module, "verify_endpoint", reject)
    monkeypatch.setattr(module.subprocess, "Popen", lambda *args, **kwargs: pytest.fail("Edge was launched"))
    with pytest.raises(module.ssl.SSLCertVerificationError):
        module.main()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows integration scripts")
def test_admin_panel_reports_missing_configuration_through_integration(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    script = Path(__file__).parent.parent / "examples" / "integrations" / "admin_panel.py"
    response, error = run_job(script)
    assert response is None
    assert "Configuration not found:" in error
    assert "config.json" in error
    assert "NOTICE.txt" in error
    assert "Traceback" not in error


def test_integration_state_is_persisted_per_button(tmp_path):
    path = tmp_path / "states.json"
    assert load_state(path, "p", "one") == ({}, "EMPTY")
    save_state(path, "p", "one", {"count": 3}, "READY", text="12ABFE")
    save_state(path, "p", "two", {"count": 9}, "ERROR")
    assert load_state(path, "p", "one") == ({"count": 3}, "READY")
    assert load_state(path, "p", "two") == ({"count": 9}, "ERROR")
    assert load_text(path, "p", "one") == "12ABFE"
    assert load_text(path, "p", "two") == ""
    with pytest.raises(ValueError):
        save_state(path, "p", "one", {"invalid": float("nan")}, "READY")
    with pytest.raises(ValueError):
        save_state(path, "p", "one", {"count": 4}, "READY", text="x" * 65)
    with pytest.raises(ValueError):
        save_state(path, "p", "one", {"count": 4}, "READY", text="bad\ntext")
    assert load_state(path, "p", "one") == ({"count": 3}, "READY")
    assert load_text(path, "p", "one") == "12ABFE"


def test_integration_display_modes_replace_previous_output(tmp_path):
    path = tmp_path / "states.json"
    save_state(path, "p", "button", {"count": 1}, "READY", "old.png", "12ABFE")
    save_state(path, "p", "button", {"count": 2}, "READY", icon="new.png")
    assert load_icon(path, "p", "button") == "new.png"
    assert load_text(path, "p", "button") == ""
    save_state(path, "p", "button", {"count": 3}, "READY", text="FF0000")
    assert load_icon(path, "p", "button") == ""
    assert load_text(path, "p", "button") == "FF0000"


def run_job(path, event="press", state=None):
    app = QApplication.instance() or QApplication([])
    job = IntegrationJob(str(path), path.parent, event, state or {})
    loop = QEventLoop()
    result = []
    job.finished.connect(lambda response, error: (result.append((response, error)), loop.quit()))
    QTimer.singleShot(10000, loop.quit)
    job.start()
    loop.exec()
    assert result
    app.processEvents()
    return result[0]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows integration scripts")
def test_integration_exchanges_json_and_event_with_real_script(tmp_path):
    script = tmp_path / "plugin.py"
    script.write_text(
        "import json, sys\n"
        "request = json.load(sys.stdin)\n"
        "print(json.dumps({'state': {'previous': request['state'], 'event': request['event']}, "
        "'badge': 'READY', 'message': 'done'}))\n",
        encoding="utf-8",
    )
    response, error = run_job(script, "long_press", {"count": 7})
    assert not error
    assert response == {"state": {"previous": {"count": 7}, "event": "long_press"},
                        "badge": "READY", "message": "done"}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows integration scripts")
def test_integration_rejects_malformed_response_and_reports_failure(tmp_path):
    script = tmp_path / "plugin.py"
    script.write_text("print('not JSON')\n", encoding="utf-8")
    response, error = run_job(script)
    assert response is None and "Invalid integration response" in error
    script.write_text("import sys\nprint('failed', file=sys.stderr)\nsys.exit(2)\n", encoding="utf-8")
    response, error = run_job(script)
    assert response is None and "code 2" in error and "failed" in error


@pytest.mark.skipif(sys.platform != "win32", reason="Windows integration scripts")
def test_example_counter_handles_press_and_long_press(tmp_path, monkeypatch):
    from PySide6.QtGui import QImage

    from dreampad.device_probe import encode_page_frames
    from dreampad.profiles import PAGE_SIZE, Button, Page

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    script = Path(__file__).parent.parent / "examples" / "integrations" / "counter.py"
    response, error = run_job(script, "press", {"count": 4})
    assert not error and response["state"]["count"] == 5
    icon = Path(response["icon"])
    five = icon.read_bytes()
    image = QImage(str(icon))
    assert not image.isNull() and (image.width(), image.height()) == (256, 256)
    assert image.pixelColor(70, 47).name() == "#ffffff"
    page = Page("Counter", ("counter",) + (None,) * (PAGE_SIZE - 1))
    button = Button("counter", "", action_type="integration", icon=str(icon))
    def device_icon_header():
        frames = encode_page_frames("a" * 32, "b" * 32, 0, 1, page, (button,),
                                    fast_icons=True, cache_icons=True, fast_reference=True)
        return next(frame for frame in frames if b" ICON_TILE " in frame)
    five_header = device_icon_header()
    icon_id = response["state"]["icon_id"]
    response, error = run_job(script, "long_press", response["state"])
    assert not error and response["state"] == {"count": 0, "icon_id": icon_id}
    assert Path(response["icon"]) == icon and icon.read_bytes() != five
    assert QImage(str(icon)).pixelColor(70, 47).name() == "#19366b"
    assert device_icon_header() != five_header
    zero = icon.read_bytes()
    second, error = run_job(script, "press")
    assert not error and second["state"]["count"] == 1
    assert second["icon"] != str(icon) and icon.read_bytes() == zero
    assert Path(second["icon"]).read_bytes() != zero


@pytest.mark.skipif(sys.platform != "win32", reason="Windows integration scripts")
def test_installed_action_executes_using_integration_protocol(tmp_path, monkeypatch, counter_action_package):
    from dreampad.plugin_install import install_package, installed_actions
    from dreampad.profiles import new_profile, save

    path = tmp_path / "profiles.json"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    profiles = [new_profile("Home")]
    save(path, profiles)
    install_package(counter_action_package, profiles, path)
    script = Path(installed_actions(path)[0].button.script_path)
    response, error = run_job(script, "press")
    assert not error and response["state"]["count"] == 1
    assert Path(response["icon"]).is_file()
    response, error = run_job(script, "long_press", response["state"])
    assert not error and response["state"]["count"] == 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows integration scripts")
def test_counter_update_preserves_count_and_button_identity(tmp_path, monkeypatch, counter_action_package):
    from dataclasses import replace
    from io import BytesIO
    from zipfile import ZIP_DEFLATED, ZipFile

    from dreampad.plugin_install import install_package, installed_actions, update_package
    from dreampad.profiles import arrange_buttons, new_profile, save

    old = BytesIO()
    with ZipFile(BytesIO(counter_action_package)) as source, ZipFile(old, "w", ZIP_DEFLATED) as dest:
        for name in source.namelist():
            contents = source.read(name)
            if name == "manifest.json":
                manifest = json.loads(contents)
                manifest["version"] = "1.0.0"
                contents = json.dumps(manifest).encode()
            dest.writestr(name, contents)
    path = tmp_path / "profiles.json"
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    profiles = [new_profile("Home")]
    save(path, profiles)
    install_package(old.getvalue(), profiles, path)
    button = replace(installed_actions(path)[0].button, id="counter-button")
    profiles[0] = arrange_buttons(profiles[0], (button,), 0)
    save(path, profiles)
    state_path = tmp_path / "states.json"
    save_state(state_path, profiles[0].id, button.id, {"count": 4}, "READY")
    updated = update_package(counter_action_package, profiles, path)
    assert updated[0].buttons[0].id == button.id
    state, _ = load_state(state_path, updated[0].id, button.id)
    response, error = run_job(Path(updated[0].buttons[0].script_path), "press", state)
    assert not error and response["state"]["count"] == 5
    assert Path(response["icon"]).is_file()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows integration scripts")
def test_integration_terminates_oversized_output(tmp_path):
    script = tmp_path / "plugin.py"
    script.write_text("print('x' * 100000)\n", encoding="utf-8")
    response, error = run_job(script)
    assert response is None and "exceeds 64 KiB" in error


@pytest.mark.skipif(sys.platform != "win32", reason="Windows integration scripts")
def test_integration_terminates_timed_out_script(tmp_path):
    app = QApplication.instance() or QApplication([])
    script = tmp_path / "plugin.py"
    script.write_text("import time\ntime.sleep(10)\n", encoding="utf-8")
    job = IntegrationJob(str(script), tmp_path, "press", {})
    loop = QEventLoop()
    result = []
    job.finished.connect(lambda response, error: (result.append((response, error)), loop.quit()))
    QTimer.singleShot(10000, loop.quit)
    job.start()
    job.timer.start(50)
    loop.exec()
    assert result and "timed out" in result[0][1]
    app.processEvents()
