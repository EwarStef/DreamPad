import json
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest

from dreampad.plugin_package import MAX_CONTENT_BYTES, read_package
from dreampad.freecad_package import build_freecad_package
from dreampad.profiles import Button, Profile, encode


def package_bytes(*, manifest=None, profile=None, extra=()):
    manifest = manifest if manifest is not None else {
        "schema_version": 1, "kind": "profile", "price": "free",
        "id": "dreampad.example", "version": "1.0.0", "name": "Example",
        "author": "Example author", "description": "A test extension", "license": "MIT",
    }
    profile = profile if profile is not None else Profile(
        "profile", "Example", ("example.exe",),
        (Button("button", "", icon="assets/icon.png", action_type="integration", script_path="assets/action.py"),),
    )
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("profile.json", encode([profile]))
        archive.writestr("assets/icon.png", b"test icon")
        archive.writestr("assets/action.py", b"print('example')")
        for name, content in extra:
            archive.writestr(name, content)
    return buffer.getvalue()


def test_read_profile_extension_without_executing_script():
    package = read_package(package_bytes())
    assert (package.identifier, package.version, package.name) == ("dreampad.example", "1.0.0", "Example")
    assert package.profile.buttons[0].script_path == "assets/action.py"
    assert package.files["assets/action.py"] == b"print('example')"


def test_accepts_standard_top_level_directory_entry():
    package = read_package(package_bytes(extra=[("assets/", b"")]))
    assert "assets/" not in package.files


def test_freecad_package_contains_profile_icons_and_artwork_licenses():
    package = read_package(build_freecad_package())
    assert package.identifier == "dreampad.freecad"
    assert package.profile.executables == ("freecad.exe",)
    assert len(package.profile.pages) > 5
    assert all(button.icon in package.files for button in package.profile.buttons if button.icon)
    assert "NOTICE.txt" in package.files
    assert "LICENSE-LGPL-2.1.txt" in package.files
    assert any(path.startswith("source/") for path in package.files)


def test_admin_panel_package_contains_integration_without_private_configuration(tmp_path):
    import importlib.util
    from pathlib import Path

    from dreampad.plugin_install import install_package, installed_plugins
    from dreampad.profiles import new_profile, save

    path = Path(__file__).parent.parent / "marketplace" / "build_admin_panel_package.py"
    spec = importlib.util.spec_from_file_location("build_admin_panel_package", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    data = module.build_admin_panel_package()
    package = read_package(data)
    assert package.identifier == "dreampad.admin-panel"
    assert package.version == "1.0.2"
    assert package.profile.executables == ("dreampad.exe",)
    assert not package.profile.auto_switch
    assert package.profile.buttons[0].script_path == "assets/admin_panel.py"
    assert set(package.files) == {"assets/admin_panel.py", "NOTICE.txt", "licenses/GPL-3.0.txt"}
    assert b"config.json" in package.files["NOTICE.txt"]
    assert package.files["licenses/GPL-3.0.txt"] == (path.parent.parent / "LICENSE").read_bytes()

    profile_path = tmp_path / "profiles.json"
    original = [new_profile("Home")]
    save(profile_path, original)
    profiles = install_package(data, original, profile_path)
    assert installed_plugins(profile_path)[0].identifier == package.identifier
    installed_script = Path(profiles[-1].buttons[0].script_path)
    assert installed_script.read_bytes() == package.files["assets/admin_panel.py"]
    assert (installed_script.parent.parent / "NOTICE.txt").read_bytes() == package.files["NOTICE.txt"]


@pytest.mark.parametrize("name", ["../outside.py", "assets/../outside.py", "assets/CON.txt", "assets/name.",
                                  "/absolute.txt"])
def test_rejects_unsafe_file_names(name):
    with pytest.raises(ValueError, match="path"):
        read_package(package_bytes(extra=[(name, b"content")]))


def test_rejects_backslash_in_archive_path():
    data = package_bytes(extra=[("assets/evil.py", b"content")])
    data = data.replace(b"assets/evil.py", b"assets\\evil.py")
    with pytest.raises(ValueError, match="Invalid or duplicate"):
        read_package(data)


def test_rejects_case_insensitive_duplicate_names():
    with pytest.raises(ValueError, match="duplicate"):
        read_package(package_bytes(extra=[("assets/ICON.png", b"other")]))


def test_rejects_symlink():
    info = ZipInfo("assets/link.py")
    info.create_system = 3
    info.external_attr = 0o120777 << 16
    with pytest.raises(ValueError, match="Invalid or duplicate"):
        read_package(package_bytes(extra=[(info, b"target")]))


def test_rejects_oversized_unpacked_content():
    with pytest.raises(ValueError, match="size limit"):
        read_package(package_bytes(extra=[("assets/large.txt", b"x" * (MAX_CONTENT_BYTES + 1))]))


def test_rejects_script_outside_package():
    profile = Profile("p", "Example", (), (Button("b", "Run", action_type="integration", script_path="C:\\evil.py"),))
    with pytest.raises(ValueError, match="Integration scripts"):
        read_package(package_bytes(profile=profile))


def test_rejects_unsupported_action():
    profile = Profile("p", "Example", (), (Button("b", "Launch", action_type="application", application_path="C:\\a.exe"),))
    with pytest.raises(ValueError, match="Unsupported extension action"):
        read_package(package_bytes(profile=profile))


def test_rejects_invalid_shortcut_before_publication():
    profile = Profile("p", "Example", (), (Button("b", "Shortcut", shortcut="not a valid key"),))
    with pytest.raises(ValueError, match="Unsupported key"):
        read_package(package_bytes(profile=profile))


def test_rejects_markup_in_publisher_name():
    manifest = {
        "schema_version": 1, "kind": "profile", "price": "free",
        "id": "dreampad.example", "version": "1.0.0", "name": "Example",
        "author": "<img src=...>", "description": "A test extension", "license": "MIT",
    }
    with pytest.raises(ValueError, match="Invalid extension author"):
        read_package(package_bytes(manifest=manifest))


def test_rejects_paid_package_until_payment_is_implemented():
    manifest = {
        "schema_version": 1, "kind": "profile", "price": "paid",
        "id": "dreampad.example", "version": "1.0.0", "name": "Example",
        "author": "Example author", "description": "A test extension", "license": "MIT",
    }
    with pytest.raises(ValueError, match="Only free"):
        read_package(package_bytes(manifest=manifest))


def test_action_package_validates_scripts_and_rejects_duplicates(counter_action_package):
    package = read_package(counter_action_package)
    assert package.kind == "action" and package.profile is None
    assert package.actions[0].button.script_path == "assets/counter.py"
    with ZipFile(BytesIO(counter_action_package)) as source:
        contents = {name: source.read(name) for name in source.namelist()}
    actions = json.loads(contents["actions.json"])
    actions["actions"].append(dict(actions["actions"][0]))
    contents["actions.json"] = json.dumps(actions).encode()
    def build():
        buffer = BytesIO()
        with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
            for name, value in contents.items():
                archive.writestr(name, value)
        return buffer.getvalue()
    with pytest.raises(ValueError, match="Invalid extension action"):
        read_package(build())
    actions["actions"] = actions["actions"][:1]
    actions["actions"][0]["script_path"] = "../outside.py"
    contents["actions.json"] = json.dumps(actions).encode()
    with pytest.raises(ValueError, match="Integration scripts"):
        read_package(build())
