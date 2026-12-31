from pathlib import Path

root = Path(SPECPATH).parent
assets = root / "desktop" / "dreampad" / "assets"

a = Analysis(
    [str(root / "desktop" / "launcher.py")],
    pathex=[str(root / "desktop")],
    datas=[(str(assets), "dreampad/assets")],
    hiddenimports=[],
    excludes=["PySide6.QtBluetooth", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtPdf"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="DreamPad",
    console=False, icon=str(assets / "dreampad-small.ico"),
)
coll = COLLECT(exe, a.binaries, a.datas, name="DreamPad")
