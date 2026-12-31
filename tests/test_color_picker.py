import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QImage

from dreampad.plugin_package import read_package
from dreampad.preview import load_png_image


ROOT = Path(__file__).parent.parent


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_color_picker_package_is_valid_action_extension():
    builder = load_module("build_color_picker_package", ROOT / "marketplace" / "build_color_picker_package.py")
    package = read_package(builder.build_color_picker_package())
    assert package.identifier == "dreampad.color-picker"
    assert package.version == "1.0.5"
    assert package.kind == "action" and package.profile is None
    assert package.actions[0].button.script_path == "assets/color_picker.py"
    assert package.actions[0].button.icon == "assets/color-picker.png"
    assert package.files["assets/color-picker.png"].startswith(b"\x89PNG\r\n\x1a\n")
    assert package.files["assets/Montserrat-Bold.ttf"] == (
        ROOT / "examples" / "integrations" / "Montserrat-Bold.ttf"
    ).read_bytes()
    assert "licenses/Montserrat-OFL.txt" in package.files
    assert "licenses/GPL-3.0.txt" in package.files


@pytest.mark.parametrize(
    ("rgb", "foreground"),
    [((18, 171, 254), "#000000"), ((0, 0, 0), "#ffffff"), ((255, 255, 255), "#000000"),
     ((17, 17, 17), "#ffffff"),
     ((117, 117, 117), "#ffffff"), ((119, 119, 119), "#000000")],
)
def test_color_picker_renders_sampled_color_and_readable_hex(monkeypatch, capsys, tmp_path, rgb, foreground):
    module = load_module("color_picker_integration", ROOT / "examples" / "integrations" / "color_picker.py")
    monkeypatch.setattr(module, "sample_cursor_color", lambda: rgb)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({
        "version": 1, "event": "press", "state": {},
    })))

    module.main()

    response = json.loads(capsys.readouterr().out)
    color = "#{:02X}{:02X}{:02X}".format(*rgb)
    assert response["state"]["color"] == color
    assert response["badge"] == "READY"
    assert response["message"].startswith(f"Sampled {color}.")
    assert "text" not in response
    icon = Path(response["icon"])
    assert icon.parent == tmp_path / "DreamPad" / "ColorPicker"
    image = QImage(str(icon))
    assert not image.isNull()
    assert image.pixelColor(0, 0).name().upper() == color
    assert any(image.pixelColor(x, y).name() == foreground
               for y in range(image.height()) for x in range(image.width()))

    scaled, error = load_png_image(str(icon), tmp_path, QSize(98, 80))
    assert not error

    def is_foreground(x, y):
        pixel = scaled.pixelColor(x, y)
        brightness = pixel.red() + pixel.green() + pixel.blue()
        return brightness < 90 if foreground == "#000000" else brightness > 675

    foreground_positions = [
        (x, y) for y in range(scaled.height()) for x in range(scaled.width())
        if is_foreground(x, y)
    ]
    assert foreground_positions
    assert max(x for x, _ in foreground_positions) - min(x for x, _ in foreground_positions) + 1 >= 85
    assert all(any(is_foreground(x, y)
                   for x in range(scaled.width() * index // 6, scaled.width() * (index + 1) // 6)
                   for y in range(scaled.height()))
               for index in range(6))
    if rgb == (0, 0, 0):
        assert any(0 < image.pixelColor(x, y).red() < 255
                   for y in range(image.height()) for x in range(image.width()))


def test_packaged_color_picker_renders_with_standard_python(tmp_path):
    builder = load_module("build_color_picker_standalone", ROOT / "marketplace" / "build_color_picker_package.py")
    package = read_package(builder.build_color_picker_package())
    for name in ("assets/color_picker.py", "assets/Montserrat-Bold.ttf"):
        path = tmp_path.joinpath(*name.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(package.files[name])
    script = tmp_path / "assets" / "color_picker.py"
    code = (
        "import pathlib, sys; "
        "path = pathlib.Path(sys.argv[1]); "
        "namespace = {'__name__': 'packaged_color_picker', '__file__': str(path)}; "
        "exec(compile(path.read_bytes(), str(path), 'exec'), namespace); "
        "namespace['sample_cursor_color'] = lambda: (17, 17, 17); "
        "namespace['main']()"
    )
    env = os.environ.copy()
    env["LOCALAPPDATA"] = str(tmp_path)
    result = subprocess.run(
        [sys.executable, "-I", "-c", code, str(script)],
        input='{"version":1,"event":"press","state":{}}',
        capture_output=True, text=True, env=env, timeout=15, check=True,
    )
    response = json.loads(result.stdout)
    assert response["state"] == {"color": "#111111"}
    assert not QImage(response["icon"]).isNull()


def test_color_picker_reports_missing_font(tmp_path):
    source = ROOT / "examples" / "integrations" / "color_picker.py"
    script = tmp_path / "color_picker.py"
    script.write_bytes(source.read_bytes())
    module = load_module("color_picker_missing_font", script)
    with pytest.raises(OSError, match="Cannot load the bundled Montserrat Bold font"):
        module.color_png((0, 0, 0))


def test_color_picker_new_icon_replaces_old_text_and_updates_device_frames(monkeypatch, capsys, tmp_path):
    from PySide6.QtWidgets import QApplication

    from dreampad.app import MainWindow
    from dreampad.device_probe import encode_page_frames
    from dreampad.integration import load_icon, load_text, save_state
    from dreampad.profiles import Button, Profile

    module = load_module("color_picker_update", ROOT / "examples" / "integrations" / "color_picker.py")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(MainWindow, "try_auto_connect_usb", lambda _self: None)
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_usb_timer.stop()
    state_path = window.integration_path
    save_state(state_path, "profile", "color", {"color": "#12ABFE"}, "READY", text="12ABFE")
    button = Button("color", "Pick screen color", action_type="integration", icon="dreampad:color-picker")
    profile = Profile("profile", "Profile", (), buttons=(button,))
    frames_by_color = []
    previous_icon = None
    previous_color = None

    for rgb in ((255, 0, 0), (0, 255, 0), (20, 38, 96), (100, 190, 255)):
        monkeypatch.setattr(module, "sample_cursor_color", lambda: rgb)
        monkeypatch.setattr(sys, "stdin", io.StringIO('{"version":1,"event":"press","state":{}}'))
        module.main()
        response = json.loads(capsys.readouterr().out)
        save_state(state_path, "profile", "color", response["state"], response["badge"], icon=response["icon"])
        assert load_text(state_path, "profile", "color") == ""
        assert load_icon(state_path, "profile", "color") == response["icon"]
        if previous_icon:
            assert response["icon"] != previous_icon
            assert QImage(previous_icon).pixelColor(0, 0).name().upper() == previous_color
        previous_icon = response["icon"]
        previous_color = response["state"]["color"]
        device_buttons = window.device_page_buttons(profile, 0)
        assert device_buttons[0].name == "" and device_buttons[0].icon == response["icon"]
        frames = encode_page_frames("a" * 32, "b" * 32, 0, 1, profile.pages[0], device_buttons,
                                    icon_background="#f2f5ff")
        assert any(b"ICON_DATA" in frame for frame in frames)
        pixels = b"".join(bytes.fromhex(frame.split()[6].decode()) for frame in frames
                          if frame.startswith(b"DREAMPAD/1 ICON_DATA "))
        image = QImage(pixels, 98, 80, 196, QImage.Format.Format_RGB16)
        sampled_background = image.pixelColor(0, 20)
        assert all(abs(actual - expected) <= 8
                   for actual, expected in zip(sampled_background.getRgb()[:3], rgb))
        frames_by_color.append(frames)

    assert len({b"".join(frames) for frames in frames_by_color}) == len(frames_by_color)
    window.close()
    app.processEvents()


def test_color_picker_reports_missing_icon_directory(monkeypatch):
    module = load_module("color_picker_no_localappdata", ROOT / "examples" / "integrations" / "color_picker.py")
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    with pytest.raises(OSError, match="LOCALAPPDATA is required"):
        module.save_color_icon((12, 34, 56))


@pytest.mark.parametrize("colorref", [0x00FEAB12, 0xFFFFFFFF])
def test_color_picker_samples_cursor_without_mouse_click(monkeypatch, colorref):
    module = load_module("color_picker_cursor", ROOT / "examples" / "integrations" / "color_picker.py")
    calls = []

    class WinFunction:
        def __init__(self, func):
            self.func = func

        def __call__(self, *args):
            return self.func(*args)

    class Library:
        pass

    user32, gdi32 = Library(), Library()

    def cursor_pos(point):
        point._obj.x, point._obj.y = -20, 42
        calls.append("cursor")
        return 1

    user32.GetPhysicalCursorPos = WinFunction(cursor_pos)
    def dpi_context(context):
        calls.append(("dpi", context.value if isinstance(context, module.ctypes.c_void_p) else context))
        return 42

    user32.SetThreadDpiAwarenessContext = WinFunction(dpi_context)
    user32.GetDC = WinFunction(lambda hwnd: calls.append("get_dc") or 123)
    user32.ReleaseDC = WinFunction(lambda hwnd, dc: calls.append(("release_dc", dc)) or 1)
    gdi32.GetPixel = WinFunction(lambda dc, x, y: calls.append(("pixel", dc, x, y)) or colorref)
    monkeypatch.setattr(module.ctypes, "WinDLL", lambda name, **kwargs: {"user32": user32, "gdi32": gdi32}[name])

    if colorref == 0xFFFFFFFF:
        with pytest.raises(OSError, match="Cannot sample"):
            module.sample_cursor_color()
    else:
        assert module.sample_cursor_color() == (0x12, 0xAB, 0xFE)
    assert calls == [("dpi", module.ctypes.c_void_p(-4).value), "cursor", "get_dc",
                     ("pixel", 123, -20, 42), ("release_dc", 123), ("dpi", 42)]
