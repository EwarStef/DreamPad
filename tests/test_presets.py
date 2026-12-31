import pytest

from dreampad.presets import PRESETS, append_preset
from dreampad.profiles import Button, Profile, decode, encode


def test_templates_add_labels_without_configuring_actions_or_replacing_existing():
    original = Button("id", "fit view", shortcut="custom")
    result = append_preset((original,), "FreeCAD")
    assert result[0] == original
    assert len(result) == len(PRESETS["FreeCAD"])
    assert all(button.shortcut == "" for button in result[1:])
    assert append_preset(result, "FreeCAD") == result
    assert len({button.id for button in result}) == len(result)
    assert decode(encode([Profile("p", "CAD", (), result)]))[0].buttons == result


def test_unknown_template_is_rejected():
    with pytest.raises(ValueError, match="Unknown preset"):
        append_preset((), "missing")
