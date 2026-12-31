"""Generate the multi-resolution Windows icon from the simplified SVG."""

from pathlib import Path
import struct

from PySide6.QtCore import QBuffer, QIODevice, QRectF, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer


ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "desktop" / "dreampad" / "assets"
SIZES = (16, 20, 24, 32, 48, 64, 128, 256)


def main() -> None:
    app = QGuiApplication.instance() or QGuiApplication([])
    renderer = QSvgRenderer(str(ASSETS / "dreampad-small.svg"))
    if not renderer.isValid():
        raise ValueError("Cannot load simplified icon SVG.")
    images: list[bytes] = []
    for size in SIZES:
        image = QImage(size, size, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(painter, QRectF(0, 0, size, size))
        painter.end()
        buffer = QBuffer()
        if not buffer.open(QIODevice.OpenModeFlag.WriteOnly) or not image.save(buffer, "PNG"):
            raise OSError(f"Cannot encode simplified icon at {size} pixels.")
        images.append(bytes(buffer.data()))
    offset = 6 + len(SIZES) * 16
    entries = bytearray()
    for size, image in zip(SIZES, images, strict=True):
        side = 0 if size == 256 else size
        entries.extend(struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(image), offset))
        offset += len(image)
    (ASSETS / "dreampad-small.ico").write_bytes(
        struct.pack("<HHH", 0, 1, len(SIZES)) + entries + b"".join(images)
    )
    app.processEvents()


if __name__ == "__main__":
    main()
