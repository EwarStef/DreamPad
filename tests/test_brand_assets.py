from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter


def test_firmware_logo_matches_transparent_desktop_icon():
    root = Path(__file__).resolve().parents[1]
    source = QImage(str(root / "desktop" / "dreampad" / "assets" / "dreampad.png"))
    assert not source.isNull() and source.hasAlphaChannel()
    assert source.pixelColor(0, 0).alpha() == 0
    expected = QImage(300, 300, QImage.Format.Format_RGB16)
    expected.fill(QColor("#0b112b"))
    painter = QPainter(expected)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.drawImage(0, 0, source.scaled(
        300, 300, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
    ))
    painter.end()
    assert (root / "firmware" / "src" / "dreampad_logo.bin").read_bytes() == expected.constBits().tobytes()
