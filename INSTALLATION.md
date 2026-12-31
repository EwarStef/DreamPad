# Installation

## DreamApp for Windows

The x64 installer installs DreamPad for the current Windows user, without
administrator access or a separate Python installation. Exit any running
DreamApp instance (previously named DreamPad) from its system-tray menu before installing or upgrading.
Run `DreamApp-Setup-0.3.0-x64.exe`, follow the installer, then open DreamApp
from the Start menu. A desktop shortcut is optional; automatic startup is not
enabled. The locally built installer is unsigned, so Windows may display an
unknown-publisher warning.

Existing data remains in `%LOCALAPPDATA%\DreamPad`, including profiles,
settings and saved icons. Uninstalling the application does not remove this
directory. The installation folder and executable retain their previous
DreamPad names for upgrade compatibility. Existing older shortcuts may remain.
Back up the data before installing or upgrading. A separately installed
Python interpreter is required only for user-selected Python scripts; see the
[user guide](USER_GUIDE.md). Firmware is not changed by the installer.

To build the installer from source on Windows x64, install Python 3.12, the
`package` extra and Inno Setup 6, then run
`python packaging\build_installer.py --iscc "C:\path\to\ISCC.exe"`.
The script runs an isolated packaged-app check before building
`dist\installer\DreamApp-Setup-0.3.0-x64.exe`. Inno Setup 6.5 and newer require
a commercial license for commercial use; check its license before building.
The installed app can also be checked without modifying user data by running
`DreamPad.exe --verify-installation` and checking its exit code.

## Development installation

Alternatively, run the prototype from source using Python 3.12. From PowerShell
in this directory:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\dreampad.exe
```

Alternatively run `.\.venv\Scripts\python.exe -m dreampad.app`.

The GitHub Actions build currently produces a desktop wheel and separate firmware
images as workflow artifacts, not a published release. To use a downloaded wheel,
create a Python 3.12 virtual environment and run
`.\.venv\Scripts\python.exe -m pip install path\to\dreampad-0.1.1-py3-none-any.whl`,
then start `.\.venv\Scripts\dreampad.exe`. The wheel still requires Python
and its dependencies; it is not a standalone executable.

## Firmware

The experimental LVGL 9 firmware displays Home and profile pages and supports
USB connections to the desktop application. Parts have been
tested on a 5B board, but long-running reliability is unverified. Do not flash
it over firmware you need to keep.

PlatformIO Core or the VS Code PlatformIO extension is required. Build from
PowerShell:

```powershell
cd firmware
pio run -e waveshare_5b
```

The pinned PlatformIO Espressif32 platform supplies ESP-IDF 5.4. The generic
ESP32-S3 board definition is adjusted for 16 MB flash and octal PSRAM; it is not
a Waveshare board support package. Project defaults select a 240 MHz CPU clock.
Display initialization uses Espressif's
ESP32_Display_Panel 2.0.0 board definition with LVGL 9.2.2. The diagnostic
uses UART0 as its primary console and USB Serial/JTAG as a secondary output
shared with the experimental probe. On this board GPIO43/44 are connected to RS485.
The project partition table has one 2 MiB factory app slot; OTA is not
configured. It also reserves an 8 MiB LittleFS partition named `dp_pages` at
`0x210000`. After building the firmware, generate the initial LittleFS image
from the repository root with:

```powershell
pio run -d firmware -e waveshare_5b
& "$env:USERPROFILE\.platformio\packages\tool-ninja\ninja.exe" `
  -C "firmware\.pio\build\waveshare_5b" littlefs_dp_pages_bin
```

This creates `firmware/.pio/build/waveshare_5b/dp_pages.bin`, a valid 8 MiB
filesystem containing only the seed `README.txt`. It is not automatically
flashed. Firmware deliberately does not format the partition when mounting
fails; use the image only when provisioning a new or intentionally replaced
`dp_pages` partition.

Older devices can still have a 1 MiB factory slot or a different partition
table. Read and verify the actual table before flashing; writing only an app
larger than the existing slot will not update it. Changing a device's partition
table requires an explicit migration, verified backups and a recovery plan.
Do not manually erase NVS or overwrite `dp_pages` if it contains data to keep.
The current firmware reports NVS initialization errors without erasing the
partition. A successful build alone does not migrate a device.

The initial debug-optimized build encountered a compiler internal error in the
ESP-IDF RGB LCD driver on the development machine. The provided defaults use
size optimization, and a single-worker build succeeded. If needed, use
`pio run -e waveshare_5b -j 1`. A generated `sdkconfig.waveshare_5b` preserves
previous choices; after changing defaults, review or regenerate it before
rebuilding. Bluetooth must be disabled in that generated configuration; the
firmware build rejects configurations that enable it.

Flashing will overwrite firmware on the board;
no flashing is performed by the build command. See the vendor's
[5B hardware documentation](https://www.waveshare.com/wiki/ESP32-S3-Touch-LCD-5)
before connecting or flashing the board.
