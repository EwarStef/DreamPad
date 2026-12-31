"""Generate little-endian ARGB8888 Home volume icons from the desktop library."""

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT / "desktop" / "dreampad" / "assets" / "icons"
OUTPUT = ROOT / "firmware" / "src" / "home_volume_icons.bin"


def main() -> None:
    if sys.byteorder != "little":
        raise RuntimeError("The firmware image data requires a little-endian host.")
    data = bytearray()
    for name in ("volume-up", "volume-down", "volume-mute", "volume-on"):
        image = QImage(str(ICONS / f"{name}.png"))
        if image.isNull():
            raise OSError(f"Cannot load icon: {name}")
        image = image.scaled(60, 48, Qt.AspectRatioMode.IgnoreAspectRatio,
                             Qt.TransformationMode.SmoothTransformation).convertToFormat(QImage.Format.Format_ARGB32)
        data.extend(image.constBits().tobytes())
    OUTPUT.write_bytes(data)


if __name__ == "__main__":
    main()
