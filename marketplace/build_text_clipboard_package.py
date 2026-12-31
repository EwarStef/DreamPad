"""Build the text clipboard action extension for review."""

import argparse
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "desktop"))

from dreampad.plugin_package import read_package


def build_text_clipboard_package() -> bytes:
    manifest = {
        "schema_version": 1, "kind": "action", "price": "free",
        "id": "dreampad.text-clipboard", "version": "1.0.0", "name": "Text Clipboard",
        "author": "DreamApp", "license": "GPL-3.0-or-later",
        "description": "Copy and paste text in independent button slots. Long press clears a slot.",
    }
    actions = {"schema_version": 1, "actions": [{
        "id": "text-clipboard", "name": "Text Clipboard", "category": "Text",
        "description": "Press to copy selected text, then press to paste; hold to clear this slot.",
        "icon": "assets/text-clipboard.png", "script_path": "assets/text_clipboard.py",
    }]}
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("actions.json", json.dumps(actions))
        archive.write(ROOT / "examples" / "integrations" / "text_clipboard.py", "assets/text_clipboard.py")
        archive.write(ROOT / "desktop" / "dreampad" / "shortcuts.py", "assets/shortcuts.py")
        archive.write(ROOT / "examples" / "integrations" / "text-clipboard.png", "assets/text-clipboard.png")
        archive.write(ROOT / "examples" / "integrations" / "text-clipboard.svg", "source/text-clipboard.svg")
        archive.write(ROOT / "LICENSE", "licenses/GPL-3.0.txt")
        archive.writestr(
            "NOTICE.txt",
            "Text Clipboard\n\n"
            "The first press copies the selected text in the active application. "
            "Further presses paste it; a long press clears that button's slot.\n"
            "Each button has its own slot. Ctrl+C and Ctrl+V change the Windows clipboard.\n\n"
            "Configuration: %LOCALAPPDATA%\\DreamPad\\TextClipboard\\config.json\n"
            'Set "storage" to "session" (default, needs updated DreamApp) or "persistent".\n'
            "Persistent slots are saved unencrypted in DreamApp integration_states.json. "
            "Do not store secrets in persistent slots. Clear each persistent slot before "
            "switching to session mode; changing the file alone does not erase stored text.\n"
            "Only text is supported. A slot holds at most 60 KB of JSON-encoded text.\n",
        )
    data = buffer.getvalue()
    read_package(data)
    return data


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New ZIP file to create; existing files are not overwritten.")
    args = parser.parse_args()
    with args.output.open("xb") as file:
        file.write(build_text_clipboard_package())
    print(f"Created {args.output}")


if __name__ == "__main__":
    main()
