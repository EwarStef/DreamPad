from dataclasses import replace
import importlib.util
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from dreampad.freecad_package import build_freecad_package
import dreampad.plugin_install as plugin_install
from dreampad.plugin_install import install_package, installed_actions, installed_plugins, uninstall_package, update_package
from dreampad.profiles import PAGE_SIZE, Button, Page, arrange_buttons, load, new_profile, save


@pytest.fixture
def freecad_package():
    return build_freecad_package()


@pytest.fixture(autouse=True)
def isolate_icon_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(
        plugin_install, "_icon_root",
        lambda identifier, directory: tmp_path / "application-assets" / identifier.rsplit(".", 1)[-1] / directory,
    )


def test_update_changes_only_icons_owned_by_updated_package(tmp_path, freecad_package):
    path = tmp_path / "profiles.json"
    external_icon = tmp_path / "personal.png"
    external_icon.write_bytes(b"personal")
    original = [new_profile("Home")]
    save(path, original)
    profiles = install_package(freecad_package, original, path)
    old_icon = Path(profiles[-1].buttons[0].icon)
    assert old_icon.parent.parent.name == "freecad"
    profiles[0] = arrange_buttons(profiles[0], (
        Button("personal", "Personal", icon=str(external_icon)),
        replace(profiles[-1].buttons[0], id="copied"),
    ), 0)
    save(path, profiles)
    output = BytesIO()
    with ZipFile(BytesIO(freecad_package)) as source, ZipFile(output, "w", ZIP_DEFLATED) as dest:
        for name in source.namelist():
            contents = source.read(name)
            if name == "manifest.json":
                manifest = json.loads(contents)
                manifest["version"] = "1.0.3"
                contents = json.dumps(manifest).encode()
            dest.writestr(name, contents)
    updated = update_package(output.getvalue(), profiles, path)
    assert updated[0].buttons[0].icon == str(external_icon)
    new_icon = Path(updated[-1].buttons[0].icon)
    assert updated[0].buttons[1].icon == str(new_icon)
    assert new_icon != old_icon and new_icon.read_bytes() == old_icon.read_bytes()


def test_update_moves_legacy_plugin_icon_without_touching_other_icons(tmp_path, freecad_package):
    path = tmp_path / "profiles.json"
    original = [new_profile("Home")]
    save(path, original)
    profiles = install_package(freecad_package, original, path)
    record = installed_plugins(path)[0]
    original_icon = Path(profiles[-1].buttons[0].icon)
    legacy_icon = tmp_path / "plugin-assets" / record.asset_directory / "assets" / original_icon.name
    legacy_icon.parent.mkdir(parents=True, exist_ok=True)
    legacy_icon.write_bytes(original_icon.read_bytes())
    button = replace(profiles[-1].buttons[0], icon=str(legacy_icon))
    profiles[-1] = replace(profiles[-1], buttons=(button, *profiles[-1].buttons[1:]))
    save(path, profiles)
    output = BytesIO()
    with ZipFile(BytesIO(freecad_package)) as source, ZipFile(output, "w", ZIP_DEFLATED) as dest:
        for name in source.namelist():
            contents = source.read(name)
            if name == "manifest.json":
                manifest = json.loads(contents)
                manifest["version"] = "1.0.3"
                contents = json.dumps(manifest).encode()
            dest.writestr(name, contents)
    updated = update_package(output.getvalue(), profiles, path)
    new_icon = Path(updated[-1].buttons[0].icon)
    assert new_icon != legacy_icon and new_icon.read_bytes() == legacy_icon.read_bytes()
    assert new_icon.parent.parent.name == "freecad"


def test_install_and_uninstall_preserving_profile_and_icons(tmp_path, freecad_package):
    path = tmp_path / "profiles.json"
    original = [new_profile("Home"), new_profile("CAD", ("freecad.exe",))]
    save(path, original)
    with pytest.raises(ValueError, match="already assigned"):
        install_package(freecad_package, original, path)
    assert load(path) == original

    updated = install_package(freecad_package, original, path, transfer_executables=True)
    assert load(path) == updated
    assert updated[1].executables == ()
    profile = updated[-1]
    assert profile.executables == ("freecad.exe",)
    assert all(Path(button.icon).is_file() for button in profile.buttons if button.icon)
    assert installed_plugins(path)[0].profile_id == profile.id

    kept = uninstall_package("dreampad.freecad", updated, path, remove_profile=False)
    assert kept == updated
    assert load(path) == updated
    assert installed_plugins(path) == []
    assert all(Path(button.icon).is_file() for button in profile.buttons if button.icon)


def test_uninstall_can_remove_only_the_created_profile(tmp_path, freecad_package):
    path = tmp_path / "profiles.json"
    original = [new_profile("Home"), new_profile("Other", ("other.exe",))]
    save(path, original)
    updated = install_package(freecad_package, original, path)
    result = uninstall_package("dreampad.freecad", updated, path, remove_profile=True)
    assert result == original
    assert load(path) == original


def test_duplicate_install_and_profile_collision_do_not_change_profiles(tmp_path, freecad_package):
    path = tmp_path / "profiles.json"
    original = [new_profile("Home")]
    save(path, original)
    updated = install_package(freecad_package, original, path)
    with pytest.raises(ValueError, match="already installed"):
        install_package(freecad_package, updated, path)
    assert load(path) == updated
    kept = uninstall_package("dreampad.freecad", updated, path, remove_profile=False)
    with pytest.raises(ValueError, match="name already exists"):
        install_package(freecad_package, kept, path)
    assert load(path) == updated


def test_install_rolls_back_profile_when_registry_write_fails(tmp_path, freecad_package, monkeypatch):
    path = tmp_path / "profiles.json"
    original = [new_profile("Home")]
    save(path, original)

    def fail_registry(*args):
        raise OSError("disk full")

    monkeypatch.setattr(plugin_install, "_save_registry", fail_registry)
    with pytest.raises(OSError, match="disk full"):
        install_package(freecad_package, original, path)
    assert load(path) == original
    assert installed_plugins(path) == []
    assert list((tmp_path / "plugin-assets").iterdir()) == []


@pytest.fixture
def admin_packages():
    path = Path(__file__).parent.parent / "marketplace" / "build_admin_panel_package.py"
    spec = importlib.util.spec_from_file_location("admin_package_for_update", path)
    assert spec and spec.loader
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    current = builder.build_admin_panel_package()
    old_buffer = BytesIO()
    with ZipFile(BytesIO(current)) as source, ZipFile(old_buffer, "w", ZIP_DEFLATED) as old:
        for name in source.namelist():
            contents = source.read(name)
            if name == "manifest.json":
                manifest = json.loads(contents)
                manifest["version"] = "1.0.0"
                contents = json.dumps(manifest).encode()
            elif name == "assets/admin_panel.py":
                contents = b"old script"
            old.writestr(name, contents)
        old.writestr("assets/old-extra.py", b"additional script")
    return old_buffer.getvalue(), current


def test_update_preserves_profile_navigation_and_copied_buttons(tmp_path, admin_packages):
    old, current = admin_packages
    path = tmp_path / "profiles.json"
    original = [new_profile("Home")]
    save(path, original)
    profiles = install_package(old, original, path)
    extension = profiles[-1]
    original_script = Path(extension.buttons[0].script_path)
    shortcut = Button("navigate", "AdminPanel", action_type="navigate",
                      target_profile_id=extension.id, target_page_id=extension.pages[0].id)
    home = arrange_buttons(profiles[0], (shortcut,), 0)
    copied = replace(extension.buttons[0], id="copy", name="My copy")
    other = arrange_buttons(new_profile("Other"), (copied,), 0)
    profiles = [home, replace(extension, executables=("dreampad.exe",)), other]
    save(path, profiles)

    updated = update_package(current, profiles, path)

    assert load(path) == updated
    assert updated[0] == home
    assert updated[1].id == extension.id
    assert updated[1].pages == extension.pages
    assert updated[1].executables == ("dreampad.exe",)
    assert updated[2].buttons[0].name == "My copy"
    new_script = Path(updated[1].buttons[0].script_path)
    assert new_script == Path(updated[2].buttons[0].script_path)
    assert new_script.read_bytes() != original_script.read_bytes()
    assert original_script.read_bytes() == b"old script"
    record = installed_plugins(path)[0]
    assert (record.version, record.profile_id) == ("1.0.2", extension.id)


def test_update_refuses_missing_referenced_asset_and_older_versions(tmp_path, admin_packages):
    old, current = admin_packages
    path = tmp_path / "profiles.json"
    original = [new_profile("Home")]
    save(path, original)
    profiles = install_package(old, original, path)
    extension = profiles[-1]
    extra_script = Path(extension.buttons[0].script_path).with_name("old-extra.py")
    changed = replace(extension.buttons[0], script_path=str(extra_script))
    profiles[-1] = replace(extension, buttons=(changed,))
    save(path, profiles)
    with pytest.raises(ValueError, match="missing a referenced extension file"):
        update_package(current, profiles, path)
    with pytest.raises(ValueError, match="newer version"):
        update_package(old, profiles, path)
    assert load(path) == profiles
    assert installed_plugins(path)[0].version == "1.0.0"


def test_update_rolls_back_when_registry_write_fails(tmp_path, admin_packages, monkeypatch):
    old, current = admin_packages
    path = tmp_path / "profiles.json"
    original = [new_profile("Home")]
    save(path, original)
    profiles = install_package(old, original, path)
    before = installed_plugins(path)

    def fail_registry(*args):
        raise OSError("disk full")

    monkeypatch.setattr(plugin_install, "_save_registry", fail_registry)
    with pytest.raises(OSError, match="disk full"):
        update_package(current, profiles, path)
    assert load(path) == profiles
    assert installed_plugins(path) == before
    assert len(list((tmp_path / "plugin-assets").iterdir())) == 1


def test_action_install_update_and_remove_preserves_buttons(tmp_path, counter_action_package):
    path = tmp_path / "profiles.json"
    original = [new_profile("Home"), new_profile("Other")]
    save(path, original)
    profiles = install_package(counter_action_package, original, path)
    assert profiles == original and load(path) == original
    action = installed_actions(path)[0]
    old_script = Path(action.button.script_path)
    button = replace(action.button, id="my-counter")
    profiles[0] = arrange_buttons(profiles[0], (button,), 0)
    save(path, profiles)
    output = BytesIO()
    with ZipFile(BytesIO(counter_action_package)) as source, ZipFile(output, "w", ZIP_DEFLATED) as dest:
        for name in source.namelist():
            contents = source.read(name)
            if name == "manifest.json":
                manifest = json.loads(contents)
                manifest["version"] = "1.0.2"
                contents = json.dumps(manifest).encode()
            dest.writestr(name, contents)
    updated = update_package(output.getvalue(), profiles, path)
    assert updated[0].buttons[0].id == button.id
    assert Path(updated[0].buttons[0].script_path) != old_script
    assert Path(updated[0].buttons[0].script_path).read_bytes() == old_script.read_bytes()
    assert installed_actions(path)[0].button.script_path == updated[0].buttons[0].script_path
    removed = uninstall_package("dreampad.counter", updated, path, remove_profile=True)
    assert removed == updated == load(path)
    assert installed_actions(path) == [] and old_script.exists()
    assert Path(removed[0].buttons[0].script_path).exists()


def test_action_package_read_is_bounded_and_errors_are_reported(tmp_path, counter_action_package):
    path = tmp_path / "profiles.json"
    profiles = [new_profile("Home")]
    save(path, profiles)
    install_package(counter_action_package, profiles, path)
    record = installed_plugins(path)[0]
    archive = tmp_path / "plugin-assets" / record.asset_directory / "package.zip"
    with archive.open("wb") as file:
        file.truncate(plugin_install.MAX_PACKAGE_BYTES + 1)
    with pytest.raises(ValueError, match="size limit"):
        installed_actions(path)


def test_action_update_failure_rolls_back_registry_and_profiles(tmp_path, counter_action_package, monkeypatch):
    path = tmp_path / "profiles.json"
    profiles = [new_profile("Home")]
    save(path, profiles)
    install_package(counter_action_package, profiles, path)
    profiles[0] = arrange_buttons(profiles[0], (installed_actions(path)[0].button,), 0)
    save(path, profiles)
    records = installed_plugins(path)
    output = BytesIO()
    with ZipFile(BytesIO(counter_action_package)) as source, ZipFile(output, "w", ZIP_DEFLATED) as dest:
        for name in source.namelist():
            contents = source.read(name)
            if name == "manifest.json":
                manifest = json.loads(contents)
                manifest["version"] = "1.0.2"
                contents = json.dumps(manifest).encode()
            dest.writestr(name, contents)
    def fail_registry(*args):
        raise OSError("disk full")
    monkeypatch.setattr(plugin_install, "_save_registry", fail_registry)
    with pytest.raises(OSError, match="disk full"):
        update_package(output.getvalue(), profiles, path)
    assert load(path) == profiles and installed_plugins(path) == records
    assert len(list((tmp_path / "plugin-assets").iterdir())) == 1


def test_extension_update_cannot_rewrite_reserved_page_button(tmp_path, counter_action_package):
    path = tmp_path / "profiles.json"
    profiles = [new_profile("Home")]
    save(path, profiles)
    install_package(counter_action_package, profiles, path)
    button = replace(installed_actions(path)[0].button, id="cached-action")
    cache = Page("Cache 1", (button.id,) + (None,) * (PAGE_SIZE - 1))
    profiles[0] = replace(profiles[0], buttons=(button,), pages=profiles[0].pages + (cache,))
    save(path, profiles)
    original_registry = installed_plugins(path)
    output = BytesIO()
    with ZipFile(BytesIO(counter_action_package)) as source, ZipFile(output, "w", ZIP_DEFLATED) as dest:
        for name in source.namelist():
            contents = source.read(name)
            if name == "manifest.json":
                manifest = json.loads(contents)
                manifest["version"] = "1.0.2"
                contents = json.dumps(manifest).encode()
            dest.writestr(name, contents)
    with pytest.raises(ValueError, match="protected"):
        update_package(output.getvalue(), profiles, path)
    assert load(path) == profiles and installed_plugins(path) == original_registry
    assert len(list((tmp_path / "plugin-assets").iterdir())) == 1
    updated = update_package(output.getvalue(), profiles, path, protect_cache_pages=False)
    assert updated[0].pages[-1] == cache
    assert updated[0].buttons[0].script_path != button.script_path
