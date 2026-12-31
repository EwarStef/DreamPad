"""Build a screen color picker action extension for review."""

import argparse
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "desktop"))

from dreampad.plugin_package import read_package


def build_color_picker_package() -> bytes:
    manifest = {
        "schema_version": 1, "kind": "action", "price": "free",
        "id": "dreampad.color-picker", "version": "1.0.5", "name": "Screen Color Picker",
        "author": "DreamApp",
        "description": "Display the color under the cursor and its contrasting six-digit hexadecimal value.",
        "license": "GPL-3.0-or-later",
    }
    actions = {"schema_version": 1, "actions": [{
        "id": "sample-screen-color", "name": "Pick screen color", "category": "Screen",
        "description": (
            "Press this button to sample the screen pixel under the cursor without clicking the mouse."
        ),
        "icon": "assets/color-picker.png",
        "script_path": "assets/color_picker.py",
    }]}
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("actions.json", json.dumps(actions))
        archive.write(ROOT / "examples" / "integrations" / "color_picker.py", "assets/color_picker.py")
        archive.write(ROOT / "examples" / "integrations" / "Montserrat-Bold.ttf", "assets/Montserrat-Bold.ttf")
        archive.write(ROOT / "desktop" / "dreampad" / "assets" / "icons" / "color-picker.png",
                      "assets/color-picker.png")
        archive.write(ROOT / "LICENSE", "licenses/GPL-3.0.txt")
        archive.write(ROOT / "examples" / "integrations" / "Montserrat-OFL.txt", "licenses/Montserrat-OFL.txt")
    data = buffer.getvalue()
    read_package(data)
    return data


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New ZIP file to create; existing files are not overwritten.")
    args = parser.parse_args()
    with args.output.open("xb") as file:
        file.write(build_color_picker_package())
    print(f"Created {args.output}")


if __name__ == "__main__":
    main()
