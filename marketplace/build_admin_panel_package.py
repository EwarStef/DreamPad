"""Build a configurable private admin-panel profile extension for review."""

import argparse
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "desktop"))

from dreampad.plugin_package import read_package
from dreampad.profiles import Button, Profile, encode


def build_admin_panel_package():
    profile = Profile(
        "admin-panel", "Admin Panel", ("dreampad.exe",),
        (Button("open-admin", "Admin Panel", icon="dreampad:internet", action_type="integration",
                script_path="assets/admin_panel.py"),),
        auto_switch=False,
    )
    manifest = {
        "schema_version": 1, "kind": "profile", "price": "free",
        "id": "dreampad.admin-panel", "version": "1.0.2",
        "name": "Admin Panel", "author": "DreamApp",
        "description": (
            "Experimental private admin-panel launcher for Windows and Microsoft Edge. "
            "Requires Python 3.12 and manual configuration; see NOTICE.txt in the package."
        ),
        "license": "GPL-3.0-or-later",
    }
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("profile.json", encode([profile]))
        archive.write(ROOT / "examples" / "integrations" / "admin_panel.py", "assets/admin_panel.py")
        archive.write(ROOT / "marketplace" / "admin_panel_notice.txt", "NOTICE.txt")
        archive.write(ROOT / "LICENSE", "licenses/GPL-3.0.txt")
    package = buffer.getvalue()
    read_package(package)
    return package


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New ZIP file to create; existing files are not overwritten.")
    args = parser.parse_args()
    with args.output.open("xb") as file:
        file.write(build_admin_panel_package())
    print(f"Created {args.output}")


if __name__ == "__main__":
    main()
