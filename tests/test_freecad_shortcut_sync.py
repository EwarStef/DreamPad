import importlib.util
import json
from pathlib import Path
import xml.etree.ElementTree as ET

from dreampad.freecad_package import build_freecad_package
from dreampad.freecad_profile import SYNC_ICON_NAME
from dreampad.plugin_package import read_package


SYNC_SCRIPT = (
    Path(__file__).parent.parent / "desktop" / "dreampad" / "assets" / "freecad"
    / "sync_freecad_shortcuts.py"
)
spec = importlib.util.spec_from_file_location("sync_freecad_shortcuts", SYNC_SCRIPT)
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


def _shortcut_group(config: Path) -> ET.Element:
    root = ET.parse(config).getroot()
    node = root
    for name in ("Root", "BaseApp", "Preferences", "Shortcut"):
        node = next(child for child in node
                    if child.tag == "FCParamGroup" and child.get("Name") == name)
    return node


def _make_config(path: Path, shortcuts: dict[str, str]) -> bytes:
    root = ET.Element("FCParameters")
    node = ET.SubElement(root, "FCParamGroup", {"Name": "Root"})
    for name in ("BaseApp", "Preferences", "Shortcut"):
        node = ET.SubElement(node, "FCParamGroup", {"Name": name})
    for command, shortcut in shortcuts.items():
        ET.SubElement(node, "FCText", {"Name": command}).text = shortcut
    data = b'<?xml version="1.0" encoding="UTF-8" standalone="no" ?>\n' + ET.tostring(root, encoding="utf-8")
    path.write_bytes(data)
    return data


def test_freecad_sync_button_and_assets_are_in_profile_package():
    package = read_package(build_freecad_package())
    assert package.profile is not None
    sync_buttons = [button for button in package.profile.buttons if Path(button.icon).stem == SYNC_ICON_NAME]
    assert len(sync_buttons) == 1
    button = sync_buttons[0]
    assert button.action_type == "integration"
    assert button.shortcut == ""
    assert button.script_path == "assets/sync_freecad_shortcuts.py"
    assert button.description.endswith("(restart required)")
    assert "assets/sync_freecad_shortcuts.py" in package.files

    shortcut_map = json.loads(package.files["assets/shortcut_map.json"])
    expected = {
        Path(item.icon).stem: item.shortcut
        for item in package.profile.buttons
        if "(suggested: " in item.description
    }
    assert shortcut_map == expected


def test_shortcut_sync_skips_existing_custom_shortcuts_and_conflicts(tmp_path):
    config = tmp_path / "user.cfg"
    original = _make_config(config, {
        "PartDesign_Pad": "Ctrl+Alt+Shift+P",
        "UnrelatedCommand": "Ctrl+Alt+Shift+B",
    })
    state = tmp_path / "sync-state.json"
    result = sync._apply_shortcuts(config, {
        "PartDesign_Pad": "Ctrl+Alt+Shift+A",
        "PartDesign_Pocket": "Ctrl+Alt+Shift+B",
        "PartDesign_Fillet": "Ctrl+Alt+Shift+C",
    }, state)

    assert result["applied"] == 1
    assert result["preserved"] == 1
    assert result["conflicts"] == 1
    assert Path(result["backup"]).read_bytes() == original
    values = {item.get("Name"): item.text for item in _shortcut_group(config) if item.tag == "FCText"}
    assert values["PartDesign_Pad"] == "Ctrl+Alt+Shift+P"
    assert values["PartDesign_Fillet"] == "Ctrl+Alt+Shift+C"
    assert "PartDesign_Pocket" not in values


def test_shortcut_sync_updates_its_previous_value(tmp_path):
    config = tmp_path / "user.cfg"
    _make_config(config, {"PartDesign_Pad": "Ctrl+Alt+Shift+A"})
    state = tmp_path / "sync-state.json"
    state.write_text(json.dumps({
        "schema_version": 1,
        "configs": {str(config).casefold(): {"PartDesign_Pad": "Ctrl+Alt+Shift+A"}},
    }), encoding="utf-8")

    result = sync._apply_shortcuts(config, {"PartDesign_Pad": "Ctrl+Alt+Shift+B"}, state)

    assert result["applied"] == 1
    values = {item.get("Name"): item.text for item in _shortcut_group(config) if item.tag == "FCText"}
    assert values["PartDesign_Pad"] == "Ctrl+Alt+Shift+B"
    saved_state = json.loads(state.read_text(encoding="utf-8"))
    assert saved_state["configs"][str(config).casefold()]["PartDesign_Pad"] == "Ctrl+Alt+Shift+B"


def test_shortcut_sync_clears_a_value_it_managed_when_profile_shortcut_is_removed(tmp_path):
    config = tmp_path / "user.cfg"
    _make_config(config, {"PartDesign_Pad": "Ctrl+Alt+Shift+A"})
    state = tmp_path / "sync-state.json"
    state.write_text(json.dumps({
        "schema_version": 1,
        "configs": {str(config).casefold(): {"PartDesign_Pad": "Ctrl+Alt+Shift+A"}},
    }), encoding="utf-8")

    result = sync._apply_shortcuts(config, {"PartDesign_Pad": ""}, state)

    assert result["cleared"] == 1
    assert "PartDesign_Pad" not in {
        item.get("Name") for item in _shortcut_group(config) if item.tag == "FCText"
    }


def test_profile_shortcut_reader_uses_current_profile_values(tmp_path):
    profile_path = tmp_path / "profiles.json"
    profile_path.write_text(json.dumps({
        "profiles": [{
            "name": sync.PROFILE_NAME,
            "executables": ["freecad.exe"],
            "buttons": [{
                "icon": "C:/DreamPad/PartDesign_Pad.png",
                "shortcut": "Ctrl+Shift+P",
            }],
        }],
    }), encoding="utf-8")

    result = sync._profile_shortcuts(profile_path, {
        "PartDesign_Pad": "Ctrl+Alt+Shift+A",
        "PartDesign_Pocket": "Ctrl+Alt+Shift+B",
    })

    assert result == {
        "PartDesign_Pad": "Ctrl+Shift+P",
        "PartDesign_Pocket": "",
    }


def test_freecad_config_path_uses_active_install_version(tmp_path):
    executable = Path(r"C:\Program Files\FreeCAD 1.1\bin\FreeCAD.exe")
    assert sync._config_path(executable, tmp_path) == tmp_path / "FreeCAD" / "v1-1" / "user.cfg"
