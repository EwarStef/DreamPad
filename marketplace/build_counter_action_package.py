"""Build a simple action extension for review."""

import argparse
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "desktop"))

from dreampad.plugin_package import read_package


def build_counter_action_package():
    manifest = {
        "schema_version": 1, "kind": "action", "price": "free",
        "id": "dreampad.counter", "version": "1.0.1", "name": "Counter",
        "author": "DreamApp", "description": "Display a count on the button; long press resets.", "license": "GPL-3.0-or-later",
    }
    actions = {"schema_version": 1, "actions": [{
        "id": "counter", "name": "Counter", "category": "Examples",
        "description": "Count presses; long press resets.", "script_path": "assets/counter.py",
    }]}
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("actions.json", json.dumps(actions))
        archive.write(ROOT / "examples" / "integrations" / "counter.py", "assets/counter.py")
        archive.write(ROOT / "LICENSE", "licenses/GPL-3.0.txt")
    data = buffer.getvalue()
    read_package(data)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New ZIP file to create; existing files are not overwritten.")
    args = parser.parse_args()
    with args.output.open("xb") as file:
        file.write(build_counter_action_package())
    print(f"Created {args.output}")


if __name__ == "__main__":
    main()
