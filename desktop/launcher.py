"""Windows executable entry point and isolated installation check."""

import os
from pathlib import Path
import sys
import tempfile


def verify_installation() -> int:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication
    from pycaw.pycaw import AudioUtilities

    from dreampad.app import MainWindow
    from dreampad.bitmap_boot_probe import BitmapBootProbe
    from dreampad.freecad_package import build_freecad_package
    from dreampad.localization import load_qt_translator
    from dreampad.plugin_package import read_package
    from dreampad.preview import ICON_LIBRARY

    app = QApplication(sys.argv[:1])
    with tempfile.TemporaryDirectory(prefix="dreampad-check-") as directory:
        window = MainWindow(Path(directory) / "profiles.json", device_probe_factory=BitmapBootProbe)
        window.timer.stop()
        window.auto_usb_timer.stop()
        load_qt_translator(window)
        if not any(not QImage(str(path)).isNull() for path in ICON_LIBRARY.glob("*.png")):
            raise RuntimeError("Bundled icon library is missing or unreadable.")
        if read_package(build_freecad_package()).identifier != "dreampad.freecad":
            raise RuntimeError("Bundled FreeCAD extension is missing or invalid.")
        if not AudioUtilities:
            raise RuntimeError("A required Windows component is unavailable.")
        window.show()
        app.processEvents()
        window._quit_requested = True
        if not window.close():
            raise RuntimeError("The test window did not close.")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--verify-installation"]:
        raise SystemExit(verify_installation())
    from dreampad.app import main
    raise SystemExit(main())
