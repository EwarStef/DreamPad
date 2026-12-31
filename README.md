# DreamPad

DreamPad is an **early-stage prototype**, not yet a replacement for a commercial
control surface. The target hardware is the Waveshare ESP32-S3-Touch-LCD-5B
(1024 × 600, 16 MB flash, 8 MB PSRAM). DreamPad is the device;
the companion Windows application is called DreamApp.

## What works today

- Windows PySide6 application: create, edit, delete, import and export local profiles.
- Duplicate profiles with their pages and buttons without copying executable associations.
- Switch the desktop appearance between system, light and dark themes.
- Hide the application to the system tray while keeping profile monitoring active.
- Prevent simultaneous instances from editing the same local profiles.
- Match the foreground process to a profile and automatically display that
  profile's selected page on a connected, compatible device (enabled by
  default, toggleable).
- Follow the active application's profile in the editor without discarding
  unsaved profile fields, including Home when the Windows desktop has focus.
- Configure button names, descriptions, colors, icons, shortcuts and other
  opt-in desktop actions, including application launches and page navigation.
- Use the bundled icon library and media-key action selector.
- Create, rename and delete named profile pages, and arrange buttons in 5 × 4 slots
  (the Home page uses ten positions).
- Add label templates for FreeCAD, KiCad, Visual Studio, Outlook and Teams.
- Preview saved button labels, colors and local PNG icons in paginated layouts.
- JSON validation, atomic replacement of the local profile file and basic tests.
- PlatformIO firmware with an LVGL 9 profile display and disconnected logo
  screen; see [firmware instructions](INSTALLATION.md).
- Experimental, manually selected USB serial ping/pong connectivity check,
  tested with the desktop probe on a 5B, including reconnection.
- List detected serial ports without opening them; manual port entry remains available.
- Experimental USB telemetry for uptime and free/total internal RAM and PSRAM.
  Tested with a 5B, including reconnection.
- Firmware development version and ESP32-S3 internal temperature in the USB
  dashboard, tested on a 5B including reconnection.
- Experimental USB display transfer of one selected profile page (up to 20
  labels or icons). Action definitions remain on the computer.
- Experimental connected-device navigation between profile pages via USB;
  tested on a 5B.
- Experimental USB button-press diagnostics, tested on a 5B. The desktop can
  optionally execute configured shortcuts, short macros or script files;
  execution is disabled by default.
- Home with a large clock and date, a vertical Windows volume slider and
  ten configurable tiles.

The USB connection does **not** authenticate the device. Automatic profile
switching updates the displayed labels, colors and supported icons; unmatched foreground
apps use the Home profile when it exists uniquely. Explicitly enabling actions
allows an unauthenticated USB peer to trigger shortcuts, macros, scripts and applications with
the user's Windows permissions. Only connect trusted USB devices. HID, Wi-Fi,
plugins, OTA, a full dashboard and published releases are **not implemented**.
Other built-in profiles contain process associations only; templates contain
labels rather than application commands.
The FreeCAD profile is distributed as an extension rather than a built-in
one-click preset. Actions are not transferred to the device; they execute on
the desktop. See the [user guide](USER_GUIDE.md) for limitations and risks.

Start with [installation](INSTALLATION.md), [architecture](ARCHITECTURE.md),
and [user guide](USER_GUIDE.md). See [contributing](CONTRIBUTING.md) and
[developer guide](DEVELOPER_GUIDE.md) for development. The proposed plugin API
is described in [plugin development](PLUGIN_DEVELOPMENT_GUIDE.md).

## License

Copyright (C) 2026 DreamPad contributors

DreamPad is free software: you can redistribute it and/or modify it under the
terms of the [GNU General Public License](LICENSE) as published by the Free
Software Foundation, either version 3 of the License, or (at your option) any
later version. It is distributed without any warranty; without even the implied
warranty of merchantability or fitness for a particular purpose.

Third-party material keeps its own license:

- FreeCAD artwork: see its [notice](desktop/dreampad/assets/freecad/NOTICE.txt).
- Montserrat font and the bitmap fonts generated from it: SIL Open Font License
  1.1, see [the license text](firmware/src/LICENSE-Montserrat-OFL.txt).

DreamApp 0.3.0 and earlier public sources were released under the MIT License
and remain available under it.
