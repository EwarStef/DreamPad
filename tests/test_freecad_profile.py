from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtGui import QImage

import dreampad.freecad_profile as freecad_profile
from dreampad.freecad_profile import EXTRA_PAGES, PAGES, PROFILE_NAME, create_freecad_profile, expand_freecad_profile
from dreampad.profiles import PAGE_SIZE, Button, Page, Profile, decode, encode, new_profile
from dreampad.shortcuts import parse_macro, parse_shortcut


def test_freecad_profile_preserves_existing_profiles_and_has_usable_icons():
    old = Profile("old", "FreeCAD", ("freecad.exe",), (Button("existing", "Original"),))
    other = new_profile("Other", ("other.exe",))
    result = create_freecad_profile([old, other])
    assert result[:2] == [replace(old, executables=()), other]
    profile = result[-1]
    assert profile.name == PROFILE_NAME and profile.executables == ("freecad.exe",)
    expected_names = [
        name if start == 0 else f"{name} (cont.)"
        for name, actions in (*PAGES, *EXTRA_PAGES)
        for start in range(0, len(actions), PAGE_SIZE)
    ]
    assert [page.name for page in profile.pages] == expected_names
    assert all(len(page.slots) == PAGE_SIZE for page in profile.pages)
    assert decode(encode(result)) == result
    for button in profile.buttons:
        assert not button.name and button.description
        image = QImage(button.icon)
        assert not image.isNull() and image.width() == image.height() == 256
        if button.shortcut:
            (parse_macro if button.action_type == "macro" else parse_shortcut)(button.shortcut)
    first_page = {button.id: button for button in profile.buttons}
    modeling = [first_page[identifier] for identifier in profile.pages[0].slots[:10]]
    assert [button.description.split(" (suggested: ", 1)[0] for button in modeling] == [
        "Pad", "Pocket", "Fillet", "Chamfer", "Revolution", "Groove", "Hole",
        "Mirror", "Linear Pattern", "Polar Pattern",
    ]
    assert all(button.action_type == "shortcut" and "(suggested: " in button.description
               for button in modeling)
    suggested_by_icon = {}
    for button in profile.buttons:
        if "(suggested: " in button.description:
            icon = Path(button.icon).stem
            suggested_by_icon.setdefault(icon, button.shortcut)
            assert suggested_by_icon[icon] == button.shortcut
    assert len(set(suggested_by_icon.values())) == len(suggested_by_icon)


def test_freecad_profile_does_not_overwrite_existing_preset():
    profiles = create_freecad_profile([new_profile("FreeCAD", ("freecad.exe",))])
    with pytest.raises(ValueError, match="already exists"):
        create_freecad_profile(profiles)


def test_missing_icon_does_not_change_existing_profile(tmp_path, monkeypatch):
    old = new_profile("FreeCAD", ("freecad.exe",))
    monkeypatch.setattr(freecad_profile, "ICON_DIRECTORY", tmp_path)
    with pytest.raises(ValueError, match="icon is missing"):
        create_freecad_profile([old])
    assert old.executables == ("freecad.exe",)


def test_expand_preserves_existing_profile_and_user_shortcuts():
    pad = Button("pad", "", description="Pad", shortcut="Ctrl+Alt+Shift+P",
                 icon=str(freecad_profile.ICON_DIRECTORY / "PartDesign_Pad.png"))
    construct = Button("construct", "Construct", shortcut="G, N", action_type="macro")
    projection = Button("projection", "Projection", shortcut="G, X", action_type="macro")
    page = Page("Sketcher", ("pad", "construct", "projection") + (None,) * (PAGE_SIZE - 3))
    original = Profile("id", "FreeCAD", ("freecad.exe",), (pad, construct, projection), (page,), 0)
    updated = expand_freecad_profile(original)
    assert updated.id == original.id and updated.executables == original.executables
    assert updated.pages[0] == page and updated.selected_page_index == original.selected_page_index
    assert updated.buttons[0] == pad
    assert updated.buttons[1].shortcut == "G, N" and updated.buttons[1].description == "Construct"
    assert updated.buttons[2].shortcut == "G, X" and updated.buttons[2].description == "Projection"
    assert all(not button.name and not QImage(button.icon).isNull() for button in updated.buttons[1:])
    assert all(button.shortcut and "(suggested: " in button.description for button in updated.buttons[3:])
    assert decode(encode([updated])) == [updated]
    assert expand_freecad_profile(updated) == updated


def test_expand_does_not_overwrite_full_existing_extra_page():
    buttons = tuple(Button(str(index), f"User {index}") for index in range(PAGE_SIZE))
    page = Page(EXTRA_PAGES[0][0], tuple(button.id for button in buttons))
    original = Profile("id", "FreeCAD", (), buttons, (page,))
    with pytest.raises(ValueError, match="no free slots"):
        expand_freecad_profile(original)
    assert original.pages == (page,)
    assert original.buttons == buttons
