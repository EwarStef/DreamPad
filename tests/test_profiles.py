import json
from dataclasses import replace

import pytest

from dreampad.profiles import (
    HOME_SIZE, PAGE_SIZE, Button, Page, Profile, arrange_buttons, decode, encode, load, match_profile, migrate_home,
    copy_button, copy_button_between_profiles, move_button, save, validate_reserved_cache_pages,
)


def test_reserved_cache_pages_preserve_identity_contents_and_buttons():
    button = Button("cache-button", "Action")
    cache1 = Page("Cache 1", (button.id,) + (None,) * (PAGE_SIZE - 1))
    cache2 = Page("Cache 2", (None,) * PAGE_SIZE)
    home = Profile("home", "Home", (), (button,), (
        Page("Home", (None,) * PAGE_SIZE, "home"), cache1, cache2,
    ))
    validate_reserved_cache_pages([home], [replace(home, selected_page_index=2)])
    validate_reserved_cache_pages([home], [replace(home, pages=(home.pages[0], cache2, cache1))])
    for changed in (
        [],
        [replace(home, name="Other")],
        [replace(home, pages=home.pages[:2])],
        [replace(home, pages=(home.pages[0], replace(cache1, name="Renamed"), cache2))],
        [replace(home, buttons=(replace(button, name="Modified"),))],
        [replace(home, pages=(home.pages[0], replace(cache1, slots=(None,) * PAGE_SIZE), cache2))],
    ):
        with pytest.raises(ValueError, match="protected"):
            validate_reserved_cache_pages([home], changed)


def test_reserved_cache_page_names_cannot_be_duplicated():
    cache = Page("Cache 1", (None,) * PAGE_SIZE)
    other = Page("Other", (None,) * PAGE_SIZE)
    home = Profile("home", "Home", (), pages=(cache, other))
    duplicate = replace(home, pages=(cache, replace(other, name=" cache 1 ")))
    with pytest.raises(ValueError, match="unique"):
        validate_reserved_cache_pages([home], [duplicate])
    validate_reserved_cache_pages([duplicate], [replace(duplicate, selected_page_index=1)])
    validate_reserved_cache_pages([home], [replace(home, pages=(cache, Page("Cache 2", other.slots)))])


def test_button_allocation_skips_reserved_cache_pages():
    cache1 = Page("Cache 1", (None,) * PAGE_SIZE)
    cache2 = Page("Cache 2", (None,) * PAGE_SIZE)
    home = Profile("home", "Home", (), pages=(
        Page("Home", (None,) * PAGE_SIZE, "home"), cache1, cache2,
    ))
    buttons = tuple(Button(str(index), str(index)) for index in range(HOME_SIZE + 1))
    updated = arrange_buttons(home, buttons, 0)
    assert updated.pages[1:3] == (cache1, cache2)
    assert updated.pages[3].slots[0] == buttons[-1].id


def legacy_grid(document, version):
    document["schema_version"] = version
    for profile in document["profiles"]:
        for page in profile["pages"]:
            page["slots"].extend([None] * (32 - len(page["slots"])))


def test_default_profiles_persist_and_match_case_insensitively(tmp_path):
    path = tmp_path / "profiles.json"
    profiles = load(path)
    assert load(path) == profiles
    assert match_profile(profiles, "FREECAD.EXE").name == "FreeCAD"
    assert match_profile(profiles, "unknown.exe") is None


def test_legacy_grid_migration_preserves_pages_buttons_and_backup(tmp_path):
    path = tmp_path / "profiles.json"
    buttons = tuple(Button(str(i), f"Button {i}") for i in range(24))
    first = Page("Drawing", tuple(button.id for button in buttons[:20]))
    second = Page("Other", (None,) * PAGE_SIZE)
    original = Profile("p", "CAD", (), buttons[:20], (first, second), 1)
    document = json.loads(encode([original]))
    document["schema_version"] = 17
    data = document["profiles"][0]
    data["buttons"].extend(json.loads(encode([Profile("extra", "Extra", (), buttons[20:])]))["profiles"][0]["buttons"])
    data["pages"][0]["slots"].extend([None, "20", None, "21", "22", None, None, None, None, None, None, "23"])
    data["pages"][1]["slots"].extend([None] * 12)
    text = json.dumps(document)
    path.write_text(text, encoding="utf-8")

    profile = load(path)[0]
    assert [page.name for page in profile.pages] == ["Drawing", "Drawing (cont.)", "Other"]
    assert profile.pages[0].id == first.id and profile.pages[2].id == second.id
    assert profile.pages[1].slots[:12] == (None, "20", None, "21", "22", None, None, None, None, None, None, "23")
    assert profile.pages[2].slots == second.slots
    assert profile.selected_page_index == 2 and profile.buttons == buttons
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 18
    assert [backup.read_text(encoding="utf-8") for backup in tmp_path.glob("profiles.json.before-grid20-*.bak")] == [text]
    assert load(path)[0] == profile


def test_legacy_grid_migrates_each_overflow_page_before_the_next(tmp_path):
    buttons = tuple(Button(str(i), f"Button {i}") for i in range(44))
    original = Profile("p", "CAD", (), buttons)
    document = json.loads(encode([original]))
    data = document["profiles"][0]
    pages = data["pages"]
    pages[0]["slots"] = [str(i) for i in range(22)] + [None] * 10
    pages[1]["slots"] = [str(i) for i in range(22, 44)] + [None] * 10
    del pages[2:]
    data["selected_page_index"] = 1
    document["schema_version"] = 17
    path = tmp_path / "profiles.json"
    path.write_text(json.dumps(document), encoding="utf-8")

    profile = load(path)[0]
    assert len(profile.pages) == 4
    assert [profile.pages[i].id for i in (0, 2)] == [pages[0]["id"], pages[1]["id"]]
    assert profile.selected_page_index == 2
    assert profile.buttons == buttons
    assert profile.pages[1].slots[:3] == ("20", "21", None)
    assert profile.pages[3].slots[:3] == ("42", "43", None)
    assert load(path)[0] == profile


def test_navigation_targets_keep_page_identity_through_migration_and_edits(tmp_path):
    path = tmp_path / "profiles.json"
    original = Profile("p", "CAD", (), pages=(
        Page("First", (None,) * PAGE_SIZE), Page("Second", (None,) * PAGE_SIZE),
    ))
    legacy = json.loads(encode([original]))
    legacy_grid(legacy, 16)
    for page in legacy["profiles"][0]["pages"]:
        del page["id"]
    path.write_text(json.dumps(legacy), encoding="utf-8")
    profile = load(path)[0]
    target_id = profile.pages[1].id
    button = Button("link", "Go", action_type="navigate", target_profile_id="p", target_page_id=target_id)
    profile = arrange_buttons(profile, (button,), 0)
    assert profile.pages[1].id == target_id
    profile = move_button(profile, "link", PAGE_SIZE)
    assert profile.pages[1].id == target_id
    profile = replace(profile, pages=(replace(profile.pages[1], name="Renamed"), profile.pages[0]))
    save(path, [profile])
    restored = load(path)[0]
    assert restored.pages[0].id == target_id
    assert restored.buttons[0].target_page_id == target_id
    assert load(path)[0].pages[0].id == target_id


def test_copy_button_duplicates_configuration_without_moving_source():
    button = Button("source", "Build", shortcut="ctrl+b", color="#123456", description="Compile")
    profile = Profile("p", "CAD", (), (button,), (
        Page("First", ("source",) + (None,) * (PAGE_SIZE - 1)),
        Page("Second", (None,) * PAGE_SIZE),
    ))

    copied = copy_button(profile, "source", PAGE_SIZE + 3)

    assert copied.pages[0].slots[0] == "source"
    copied_id = copied.pages[1].slots[3]
    assert copied_id and copied_id != "source"
    assert next(item for item in copied.buttons if item.id == copied_id) == replace(button, id=copied_id)
    assert profile.pages[1].slots[3] is None


def test_copy_button_can_clone_to_another_profile_without_shared_ids():
    button = Button("source", "Build", shortcut="ctrl+b", icon="custom.png")
    source = Profile("source-profile", "Source", (), (button,), (
        Page("Source page", ("source",) + (None,) * (PAGE_SIZE - 1)),
    ))
    destination = Profile("destination-profile", "Destination", (), pages=(
        Page("Target page", (None,) * PAGE_SIZE),
    ))

    updated, copied_id = copy_button_between_profiles(
        source, "source", destination, destination.pages[0].id,
    )

    assert updated.pages[0].slots[0] == copied_id
    assert copied_id != button.id
    assert updated.buttons == (replace(button, id=copied_id),)
    assert updated.buttons[0].icon == button.icon
    assert destination.pages[0].slots[0] is None


def test_cross_profile_copy_rejects_unassigned_buttons_and_full_pages():
    source = Profile("source-profile", "Source", (), (Button("source", "Build"),), (
        Page("Source page", (None,) * PAGE_SIZE),
    ))
    destination = Profile("destination-profile", "Destination", (), pages=(
        Page("Full page", tuple(f"occupied-{index}" for index in range(PAGE_SIZE))),
    ))
    with pytest.raises(ValueError, match="not assigned"):
        copy_button_between_profiles(source, "source", destination, destination.pages[0].id)
    assigned = replace(source, pages=(
        Page("Source page", ("source",) + (None,) * (PAGE_SIZE - 1)),
    ))
    with pytest.raises(ValueError, match="no free positions"):
        copy_button_between_profiles(assigned, "source", destination, destination.pages[0].id)


@pytest.mark.parametrize(
    ("page_kind", "slot", "message"),
    [("health", 0, "health page"), ("home", HOME_SIZE, "ten button positions")],
)
def test_copy_button_rejects_restricted_pages(page_kind, slot, message):
    button = Button("source", "Build")
    profile = Profile("p", "Home", (), (button,), (
        Page("Source", ("source",) + (None,) * (PAGE_SIZE - 1)),
        Page("Target", (None,) * PAGE_SIZE, page_kind),
    ))
    with pytest.raises(ValueError, match=message):
        copy_button(profile, "source", PAGE_SIZE + slot)


def test_copy_button_rejects_occupied_or_invalid_targets():
    profile = Profile("p", "CAD", (), (Button("source", "Build"), Button("other", "Test")), (
        Page("Page", ("source", "other") + (None,) * (PAGE_SIZE - 2)),
    ))
    with pytest.raises(ValueError, match="occupied"):
        copy_button(profile, "source", 1)
    with pytest.raises(ValueError, match="out of range"):
        copy_button(profile, "source", PAGE_SIZE)
    with pytest.raises(ValueError, match="not assigned"):
        copy_button(profile, "missing", 2)


def test_navigation_requires_target_ids_and_unique_page_ids():
    button = Button("link", "Go", action_type="navigate")
    with pytest.raises(ValueError, match="target profile and page"):
        encode([Profile("p", "CAD", (), (button,))])
    page = Page("Page", (None,) * PAGE_SIZE)
    with pytest.raises(ValueError, match="Page IDs"):
        encode([Profile("p", "CAD", (), pages=(page, replace(page, name="Other")))])


def test_default_home_has_windows_folders_and_ten_available_positions(tmp_path):
    profile = load(tmp_path / "profiles.json")[0]
    assert profile.name == "Home"
    assert [(button.name, button.action_type, button.shortcut) for button in profile.buttons] == [
        ("This device", "system", "this_pc"),
        ("Documents", "system", "documents"),
        ("Downloads", "system", "downloads"),
    ]
    assert [index for index, slot in enumerate(profile.pages[0].slots) if slot is not None] == [0, 1, 2]
    assert decode(encode([profile])) == [profile]


def test_legacy_default_is_populated_once(tmp_path):
    path = tmp_path / "profiles.json"
    original = Profile("p", "Default", ())
    legacy = json.loads(encode([original]))
    legacy_grid(legacy, 5)
    path.write_text(json.dumps(legacy), encoding="utf-8")
    migrated = load(path)
    assert migrated[0].id == "p" and len(migrated[0].buttons) == 3
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 18
    save(path, [original])
    assert load(path) == [original]


def test_profile_enabled_and_folder_action_round_trip_and_v11_defaults():
    button = Button("folder", "Work", action_type="folder", folder_path=r"C:\Work")
    profile = Profile("p", "CAD", ("cad.exe",), (button,), enabled=False)
    document = json.loads(encode([profile]))
    assert decode(json.dumps(document)) == [profile]
    assert match_profile([profile], "cad.exe") is None
    legacy_grid(document, 11)
    document["profiles"][0].pop("enabled")
    document["profiles"][0]["buttons"][0]["action_type"] = "shortcut"
    document["profiles"][0]["buttons"][0].pop("folder_path")
    legacy = decode(json.dumps(document))[0]
    assert legacy.enabled and legacy.buttons[0].folder_path == ""
    legacy_grid(document, 12)
    document["profiles"][0]["enabled"] = "false"
    document["profiles"][0]["buttons"][0]["folder_path"] = ""
    with pytest.raises(ValueError, match="boolean"):
        decode(json.dumps(document))


def test_profile_automatic_switch_round_trip_and_v12_migration():
    profile = Profile("p", "CAD", ("cad.exe",), auto_switch=False)
    document = json.loads(encode([profile]))
    assert decode(json.dumps(document)) == [profile]
    assert match_profile([profile], "cad.exe") == profile
    legacy_grid(document, 12)
    del document["profiles"][0]["auto_switch"]
    assert decode(json.dumps(document))[0].auto_switch is True
    legacy_grid(document, 13)
    document["profiles"][0]["auto_switch"] = "false"
    with pytest.raises(ValueError, match="boolean"):
        decode(json.dumps(document))


def test_legacy_folder_button_gains_icon_without_overwriting_custom_icons(tmp_path):
    from dreampad.profiles import FOLDER_COLOR, FOLDER_ICON

    buttons = (
        Button("folder", "Work", "Projects", action_type="folder", folder_path=r"C:\Work"),
        Button("custom", "Custom", icon="custom.png", action_type="folder", folder_path=r"C:\Work"),
    )
    document = json.loads(encode([Profile("p", "CAD", (), buttons)]))
    legacy_grid(document, 13)
    path = tmp_path / "profiles.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    migrated = load(path)[0]
    assert migrated.buttons[0] == replace(buttons[0], name="Work", description="Work — Projects",
                                          icon=FOLDER_ICON, color=FOLDER_COLOR)
    assert migrated.buttons[1] == buttons[1]
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 18
    assert load(path)[0] == migrated
    text_button = replace(buttons[0], color="#112233")
    assert decode(encode([Profile("p", "CAD", (), (text_button,))]))[0].buttons[0] == text_button


def test_v14_folder_names_are_recovered_without_losing_descriptions(tmp_path):
    from dreampad.profiles import FOLDER_ICON

    buttons = (
        Button("a", "", "Work — Projects", icon=FOLDER_ICON, action_type="folder", folder_path=r"C:\Work"),
        Button("b", "", "Other", icon=FOLDER_ICON, action_type="folder", folder_path=r"C:\Work"),
        Button("c", "", "Custom", icon="custom.png", action_type="folder", folder_path=r"C:\Work"),
    )
    document = json.loads(encode([Profile("p", "CAD", (), buttons)]))
    legacy_grid(document, 14)
    path = tmp_path / "profiles.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    migrated = load(path)[0]
    assert [button.name for button in migrated.buttons] == ["Work", "Other", ""]
    assert [button.description for button in migrated.buttons] == [button.description for button in buttons]
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 18
    assert load(path)[0] == migrated


def test_customized_legacy_default_preserves_existing_button_and_slot(tmp_path):
    path = tmp_path / "profiles.json"
    profile = Profile("p", "Default", (), (Button("custom", "Custom"),))
    data = json.loads(encode([profile]))
    legacy_grid(data, 5)
    text = json.dumps(data)
    path.write_text(text, encoding="utf-8")
    migrated = load(path)[0]
    assert migrated.buttons[0] == profile.buttons[0]
    assert migrated.pages[0].slots[0] == "custom"
    assert len(migrated.buttons) == 4
    assert sum(button.action_type == "system" for button in migrated.buttons) == 3


def test_full_legacy_default_keeps_existing_pages_after_new_home(tmp_path):
    path = tmp_path / "profiles.json"
    buttons = tuple(Button(str(i), f"Button {i}") for i in range(PAGE_SIZE))
    profile = Profile("p", "CAD", (), buttons)
    data = json.loads(encode([profile]))
    data["profiles"][0]["name"] = "Default"
    legacy_grid(data, 5)
    path.write_text(json.dumps(data), encoding="utf-8")
    migrated = load(path)[0]
    assert migrated.pages[1].kind == "health"
    assert migrated.pages[2:] == tuple(
        replace(old, id=new.id) for old, new in zip(profile.pages, migrated.pages[2:])
    )
    assert migrated.buttons[:PAGE_SIZE] == buttons
    assert len(migrated.pages) == 3 and migrated.selected_page_index == 0


def test_v7_home_migration_preserves_all_actions_and_other_pages(tmp_path):
    buttons = (
        Button("clock", "Clock", action_type="clock"),
        Button("vol", "Volume +", shortcut="VolumeUp"),
        *(Button(str(i), f"App {i}") for i in range(34)),
    )
    old = Profile("p", "CAD", (), buttons, selected_page_index=1)
    document = json.loads(encode([old]))
    legacy_grid(document, 7)
    document["profiles"][0]["name"] = "Default"
    path = tmp_path / "profiles.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    migrated = load(path)[0]
    assert migrated.selected_page_index == 2
    assert migrated.buttons == buttons
    assert migrated.pages[0].slots[:HOME_SIZE] == tuple(str(i) for i in range(HOME_SIZE))
    assert all(slot is None for slot in migrated.pages[0].slots[HOME_SIZE:])
    assert migrated.pages[2].slots[:4] == old.pages[1].slots[:4]
    assert {slot for page in migrated.pages for slot in page.slots if slot} == {button.id for button in buttons}
    assert load(path)[0] == migrated


def test_v8_health_migration_preserves_selected_page_and_slots(tmp_path):
    buttons = (Button("first", "First"), Button("later", "Later"))
    home = Page("Home", ("first",) + (None,) * (PAGE_SIZE - 1))
    later = Page("Drawing", ("later",) + (None,) * (PAGE_SIZE - 1))
    original = Profile("p", "Default", (), buttons, (home, later), 1)
    document = json.loads(encode([original]))
    legacy_grid(document, 8)
    for page in document["profiles"][0]["pages"]:
        page.pop("kind", None)
    path = tmp_path / "profiles.json"
    path.write_text(json.dumps(document), encoding="utf-8")

    migrated = load(path)[0]
    assert migrated.buttons == buttons
    assert migrated.pages[0] == replace(home, kind="home", id=migrated.pages[0].id)
    assert migrated.pages[2] == replace(later, id=migrated.pages[2].id)
    assert migrated.pages[1].kind == "health"
    assert migrated.selected_page_index == 2
    assert load(path)[0] == migrated


def test_home_migration_never_places_overflow_on_health_page():
    buttons = tuple(Button(str(i), f"Button {i}") for i in range(12))
    home = Page("Home", tuple(button.id for button in buttons) + (None,) * (PAGE_SIZE - len(buttons)))
    health = Page("Computer health", (None,) * PAGE_SIZE, "health")
    migrated = migrate_home(Profile("p", "Home", (), buttons, (home, health)))
    assert migrated.pages[1] == health
    assert migrated.pages[2].slots[:2] == ("10", "11")
    assert decode(encode([migrated])) == [migrated]


def test_v9_default_migrates_home_kind_and_preserves_selection(tmp_path):
    profile = load(tmp_path / "source.json")[0]
    profile = replace(profile, selected_page_index=1)
    document = json.loads(encode([profile]))
    legacy_grid(document, 9)
    document["profiles"][0]["name"] = "Default"
    document["profiles"][0]["pages"][0]["kind"] = "buttons"
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    migrated = load(path)[0]
    assert migrated.pages[0].kind == "home"
    assert migrated.pages[1].kind == "health"
    assert migrated.buttons == profile.buttons and migrated.selected_page_index == 1
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 18


def test_v10_renames_default_and_preserves_colliding_home_profiles(tmp_path):
    profile = load(tmp_path / "source.json")[0]
    profile = replace(profile, pages=(profile.pages[1], profile.pages[0]), selected_page_index=1)
    other = Profile("other", "Other", (), (Button("b", "Button"),))
    collision = Profile("copy", "Home (copy)", ())
    document = json.loads(encode([profile, other, collision]))
    legacy_grid(document, 10)
    document["profiles"][0]["name"] = "Default"
    document["profiles"][1]["name"] = "Home"
    path = tmp_path / "legacy.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    migrated = load(path)
    assert [item.name for item in migrated] == ["Home", "Home (copy 2)", "Home (copy)"]
    expected_pages = tuple(replace(old, id=new.id) for old, new in zip(profile.pages, migrated[0].pages))
    assert migrated[0] == replace(profile, pages=expected_pages)
    assert migrated[1].buttons == other.buttons
    assert migrated[1].pages == tuple(
        replace(old, id=new.id) for old, new in zip(other.pages, migrated[1].pages)
    )
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 18
    assert load(path) == migrated


def test_home_slot_limit_applies_to_additions_and_moves():
    buttons = tuple(Button(str(i), f"App {i}") for i in range(HOME_SIZE))
    profile = Profile("p", "Home", (), buttons)
    updated = arrange_buttons(profile, buttons + (Button("next", "Next"),), 0)
    assert updated.pages[1].slots[0] == "next"
    with pytest.raises(ValueError, match="ten"):
        move_button(updated, "next", 10)


def test_unicode_round_trip():
    profiles = [Profile("id", "Zażółć", ("myapp.exe",))]
    assert decode(encode(profiles)) == profiles


def test_application_action_round_trips_and_v6_defaults_to_empty_path():
    button = Button("b", "Launch", action_type="application", application_path="C:\\Tools\\editor.exe")
    profile = Profile("p", "Custom", (), (button,))
    assert decode(encode([profile])) == [profile]
    legacy = json.loads(encode([Profile("p", "Custom", (), (Button("b", "Open"),))]))
    legacy_grid(legacy, 6)
    legacy["profiles"][0]["buttons"][0].pop("application_path")
    assert decode(json.dumps(legacy))[0].buttons[0].application_path == ""
    with pytest.raises(ValueError, match=".exe"):
        encode([Profile("p", "Custom", (), (replace(button, application_path="bad.bat"),))])


def test_selected_page_round_trip_and_v3_migrates_to_v12(tmp_path):
    pages = (
        Page("CAD", (None,) * PAGE_SIZE),
        Page("Sketch", (None,) * PAGE_SIZE),
    )
    profile = Profile("p", "CAD", (), pages=pages, selected_page_index=1)
    encoded = json.loads(encode([profile]))
    assert encoded["schema_version"] == 18
    assert encoded["profiles"][0]["selected_page_index"] == 1
    assert decode(json.dumps(encoded)) == [profile]

    legacy = json.dumps({
        "schema_version": 3,
        "profiles": [{
            "id": "p",
            "name": "CAD",
            "executables": [],
            "buttons": [],
            "pages": [
                {"name": page.name, "slots": list(page.slots) + [None] * 12}
                for page in pages
            ],
        }],
    })
    path = tmp_path / "profiles.json"
    path.write_text(legacy, encoding="utf-8")
    profiles = load(path)
    assert profiles[0].selected_page_index == 0
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 18
    save(path, profiles)
    migrated = json.loads(path.read_text(encoding="utf-8"))
    assert migrated["schema_version"] == 18
    assert migrated["profiles"][0]["selected_page_index"] == 0
    assert load(path) == profiles


@pytest.mark.parametrize("selected_page_index", [-1, 1, True, "0"])
def test_invalid_selected_page_index_is_rejected(selected_page_index):
    profile = Profile(
        "p", "CAD", (), pages=(Page("One", (None,) * PAGE_SIZE),),
        selected_page_index=selected_page_index,
    )
    with pytest.raises(ValueError):
        encode([profile])


@pytest.mark.parametrize("selected_page_index", [-1, 1, True, "0"])
def test_invalid_selected_page_index_is_rejected_on_import(selected_page_index):
    document = {
        "schema_version": 4,
        "profiles": [{
            "id": "p",
            "name": "CAD",
            "executables": [],
            "buttons": [],
            "pages": [{"name": "One", "slots": [None] * PAGE_SIZE}],
            "selected_page_index": selected_page_index,
        }],
    }
    with pytest.raises(ValueError):
        decode(json.dumps(document))


@pytest.mark.parametrize("entries", [
    [],
    [Profile("", "name", ())],
    [Profile("a", "", ())],
    [Profile("a", "One", ()), Profile("a", "Two", ())],
    [Profile("a", "One", ("C:\\app.exe",))],
    [Profile("a", "One", ("app.exe",)), Profile("b", "Two", ("APP.EXE",))],
])
def test_invalid_profiles_do_not_overwrite_existing_file(tmp_path, entries):
    path = tmp_path / "profiles.json"
    path.write_text("original", encoding="utf-8")
    with pytest.raises(ValueError):
        save(path, entries)
    assert path.read_text(encoding="utf-8") == "original"


@pytest.mark.parametrize("document", [
    "not json", "[]", '{"schema_version": 3, "profiles": []}',
    '{"schema_version": true, "profiles": []}',
    '{"schema_version": 1, "profiles": [null]}',
    json.dumps({"schema_version": 1, "profiles": [{"id": "1", "name": "A", "executables": "bad"}]}),
])
def test_reject_invalid_import(document):
    with pytest.raises(ValueError):
        decode(document)


def test_v1_is_migrated_with_a_backup(tmp_path):
    path = tmp_path / "profiles.json"
    legacy = '{"schema_version":1,"profiles":[{"id":"a","name":"CAD","executables":["cad.exe"]}]}'
    path.write_text(legacy, encoding="utf-8")
    profiles = load(path)
    assert profiles == [Profile("a", "CAD", ("cad.exe",), pages=profiles[0].pages)]
    assert next(tmp_path.glob("profiles.json.before-grid20-*.bak")).read_text(encoding="utf-8") == legacy
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 18
    assert load(path) == profiles


def test_buttons_round_trip():
    button = Button("b", "Fit", "Fit view", "#ABC123", "icons\\fit.png", "V, F")
    profiles = [Profile("a", "CAD", (), (button,))]
    assert decode(encode(profiles)) == profiles


def test_icon_only_button_round_trips_without_name(tmp_path):
    profile = Profile("a", "CAD", (), (Button("b", "", icon="fit.png"),))
    path = tmp_path / "profiles.json"
    save(path, [profile])
    assert load(path) == [profile]


@pytest.mark.parametrize("buttons", [
    (Button("b", "", action_type="clock"),),
    (Button("b", "Button", color="red"),),
    (Button("b", "One"), Button("b", "Two")),
])
def test_invalid_buttons_are_rejected_without_overwriting(tmp_path, buttons):
    path = tmp_path / "profiles.json"
    path.write_text("original", encoding="utf-8")
    with pytest.raises(ValueError):
        save(path, [Profile("a", "CAD", (), buttons)])
    assert path.read_text(encoding="utf-8") == "original"


@pytest.mark.parametrize("buttons", [
    None, ["bad"], [{"id": "b"}],
    [{"id": "b", "name": "Name", "description": "", "color": "#0078D4", "icon": "", "shortcut": 3}],
])
def test_reject_invalid_v2_buttons(buttons):
    document = json.dumps({"schema_version": 2, "profiles": [
        {"id": "a", "name": "CAD", "executables": [], "buttons": buttons}
    ]})
    with pytest.raises(ValueError):
        decode(document)


def test_v2_migrates_all_button_fields_and_positions_with_backup(tmp_path):
    path = tmp_path / "profiles.json"
    buttons = [
        {"id": str(i), "name": f"B{i}", "description": "d", "color": "#ABC123",
         "icon": "a.png", "shortcut": "Ctrl+A"} for i in range(PAGE_SIZE + 1)
    ]
    legacy = json.dumps({"schema_version": 2, "profiles": [
        {"id": "p", "name": "CAD", "executables": ["cad.exe"], "buttons": buttons}
    ]})
    path.write_text(legacy, encoding="utf-8")
    profiles = load(path)
    assert next(tmp_path.glob("profiles.json.before-grid20-*.bak")).read_text(encoding="utf-8") == legacy
    assert profiles[0].pages[0].slots[-1] == str(PAGE_SIZE - 1)
    assert profiles[0].pages[1].slots[0] == str(PAGE_SIZE)
    save(path, profiles)
    assert json.loads(path.read_text(encoding="utf-8"))["schema_version"] == 18
    assert load(path) == profiles
    assert profiles[0].buttons[-1] == Button(str(PAGE_SIZE), f"B{PAGE_SIZE}", "d", "#ABC123", "a.png", "Ctrl+A")


def test_action_configuration_round_trip_and_v4_migration():
    button = Button("b", "Run", shortcut="Ctrl+F, F5", action_type="macro", script_path="scripts\\run.py")
    profile = Profile("p", "CAD", (), (button,))
    encoded = json.loads(encode([profile]))
    assert decode(json.dumps(encoded)) == [profile]
    legacy = encoded.copy()
    legacy_grid(legacy, 4)
    legacy["profiles"][0]["buttons"][0].pop("action_type")
    legacy["profiles"][0]["buttons"][0].pop("script_path")
    migrated = decode(json.dumps(legacy))[0].buttons[0]
    assert migrated.shortcut == "Ctrl+F, F5"
    assert migrated.action_type == "shortcut"
    assert migrated.script_path == ""


def test_invalid_action_configuration_is_rejected():
    profile = Profile("p", "CAD", (), (Button("b", "Run", action_type="command"),))
    with pytest.raises(ValueError, match="action"):
        encode([profile])


def test_failed_migration_replace_preserves_original_file(tmp_path, monkeypatch):
    path = tmp_path / "profiles.json"
    legacy = '{"schema_version":2,"profiles":[{"id":"p","name":"CAD","executables":[],"buttons":[]}]}'
    path.write_text(legacy, encoding="utf-8")
    def fail_replace(*_args):
        raise OSError("replacement failed")

    monkeypatch.setattr("dreampad.profiles.os.replace", fail_replace)
    with pytest.raises(OSError, match="replacement failed"):
        load(path)
    assert path.read_text(encoding="utf-8") == legacy
    assert next(tmp_path.glob("profiles.json.before-grid20-*.bak")).read_text(encoding="utf-8") == legacy


def test_failed_migration_backup_preserves_original_file(tmp_path, monkeypatch):
    path = tmp_path / "profiles.json"
    legacy = '{"schema_version":2,"profiles":[{"id":"p","name":"CAD","executables":[],"buttons":[]}]}'
    path.write_text(legacy, encoding="utf-8")
    open_file = type(path).open

    def fail_backup(self, *args, **kwargs):
        if ".before-grid20-" in self.name:
            raise OSError("backup failed")
        return open_file(self, *args, **kwargs)

    monkeypatch.setattr(type(path), "open", fail_backup)
    with pytest.raises(OSError, match="backup failed"):
        load(path)
    assert path.read_text(encoding="utf-8") == legacy
    assert not list(tmp_path.glob("profiles.json.before-grid20-*.bak"))


def test_empty_named_pages_and_sparse_slots_round_trip():
    button = Button("b", "Fit")
    slots = [None] * PAGE_SIZE
    slots[17] = button.id
    pages = (Page("Empty", (None,) * PAGE_SIZE), Page("Sketch", tuple(slots)))
    profile = Profile("p", "CAD", (), (button,), pages)
    assert decode(encode([profile])) == [profile]


def test_one_hundred_named_empty_pages_round_trip():
    pages = tuple(Page(f"Page {i}", (None,) * PAGE_SIZE) for i in range(1, 101))
    profile = Profile("p", "CAD", (), pages=pages)
    restored = decode(encode([profile]))[0]
    assert len(restored.pages) == 100
    assert restored.pages[99].name == "Page 100"


def test_new_buttons_use_selected_page_without_disturbing_other_slots():
    first, second = Button("a", "One"), Button("b", "Two")
    slots = [None] * PAGE_SIZE
    slots[17] = first.id
    profile = Profile("p", "CAD", (), (first,), (
        Page("One", tuple(slots)), Page("Two", (None,) * PAGE_SIZE),
    ))
    updated = arrange_buttons(profile, (first, second), 1)
    assert updated.pages[0].slots[17] == "a"
    assert updated.pages[1].slots[0] == "b"
    removed = arrange_buttons(updated, (second,), 1)
    assert removed.pages[0].slots[17] is None
    assert removed.pages[1].slots[0] == "b"


@pytest.mark.parametrize("slots", [
    [None] * (PAGE_SIZE - 1),
    ["b"] * PAGE_SIZE,
    ["unknown"] + [None] * (PAGE_SIZE - 1),
    [None] * PAGE_SIZE,
    [True] + [None] * (PAGE_SIZE - 1),
])
def test_invalid_v3_layout_is_rejected(slots):
    document = json.dumps({"schema_version": 3, "profiles": [{
        "id": "p", "name": "CAD", "executables": [],
        "buttons": [{"id": "b", "name": "Fit", "description": "", "color": "#0078D4", "icon": "", "shortcut": ""}],
        "pages": [{"name": "One", "slots": slots}],
    }]})
    with pytest.raises(ValueError):
        decode(document)
