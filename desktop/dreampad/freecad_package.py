"""Build a portable FreeCAD profile extension from the bundled preset."""

from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from .freecad_profile import ICON_DIRECTORY, SUGGESTED_SHORTCUTS, SYNC_ICON_NAME, create_freecad_profile
from .plugin_package import read_package
from .profiles import encode


def build_freecad_package() -> bytes:
    profile = create_freecad_profile([])[0]
    sync_buttons = [button for button in profile.buttons if Path(button.icon).stem == SYNC_ICON_NAME]
    if len(sync_buttons) != 1:
        raise ValueError("The FreeCAD profile must contain exactly one shortcut-sync button.")
    sync_button = sync_buttons[0]
    profile = replace(
        profile,
        buttons=tuple(
            replace(
                button,
                description="Sync FreeCAD shortcuts (restart required)",
                shortcut="",
                action_type="integration",
                script_path="assets/sync_freecad_shortcuts.py",
            ) if button.id == sync_button.id else button
            for button in profile.buttons
        ),
    )
    icons = {Path(button.icon) for button in profile.buttons if button.icon}
    profile = replace(
        profile,
        buttons=tuple(replace(button, icon=f"assets/{Path(button.icon).name}") if button.icon else button
                      for button in profile.buttons),
    )
    manifest = {
        "schema_version": 1,
        "kind": "profile",
        "price": "free",
        "id": "dreampad.freecad",
        "version": "1.0.2",
        "name": "FreeCAD",
        "author": "DreamApp",
        "description": "FreeCAD 1.1.4 profile, proposed shortcuts and a sync button; restart required.",
        "license": "See NOTICE.txt and included licenses for artwork.",
    }
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        archive.writestr("profile.json", encode([profile]))
        archive.writestr(
            "assets/shortcut_map.json",
            json.dumps({key: value for key, value in SUGGESTED_SHORTCUTS.items() if key != SYNC_ICON_NAME},
                       ensure_ascii=True, indent=2, sort_keys=True),
        )
        archive.write(ICON_DIRECTORY / "sync_freecad_shortcuts.py", "assets/sync_freecad_shortcuts.py")
        for icon in sorted(icons):
            archive.write(icon, f"assets/{icon.name}")
        for name in ("NOTICE.txt", "sources.txt", "LICENSE-LGPL-2.1.txt", "LICENSE-CC-BY-SA-4.0.txt"):
            archive.write(ICON_DIRECTORY / name, name)
        for source in sorted((ICON_DIRECTORY / "source").glob("*.svg")):
            archive.write(source, f"source/{source.name}")
    package = buffer.getvalue()
    read_package(package)
    return package
