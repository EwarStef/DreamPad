# Developer guide

Use Python 3.12 and install the test extra as in [installation](INSTALLATION.md).
Run:

```powershell
.\.venv\Scripts\python.exe -m pytest
```

CI also measures desktop statement coverage and requires at least 80%:

```powershell
.\.venv\Scripts\python.exe -m pytest --cov=dreampad --cov-report=term --cov-fail-under=80
```

This threshold does not measure firmware coverage or replace hardware testing.
The Qt smoke test uses the offscreen platform. The current model and storage
are in `desktop/dreampad/profiles.py`, foreground detection in `foreground.py`,
and the prototype view in `app.py`. The UI is not yet a complete MVVM
implementation. Do not silently change the configuration schema; add a migration
and tests when changing it.

Desktop language strings and settings are maintained in
`desktop/dreampad/localization.py`. Keep source strings in English, add Polish
translations for new UI messages, and leave profile names, paths, shortcuts
and external error details unchanged. Static controls are rebound when the
language changes; use `LocalizedLabel` for status text that changes while the
window is open. Polish standard dialog buttons use PySide6's `qtbase_pl`
translation resource. Tests default to English regardless of the host locale;
language-specific tests override that default.

The firmware compile-time tests are `firmware/test/navigation_test.cpp`,
`firmware/test/usb_probe_test.cpp`, `firmware/test/profile_page_protocol_test.cpp`,
`firmware/test/profile_menu_protocol_test.cpp`,
`firmware/test/profile_touch_test.cpp`, `firmware/test/tile_state_protocol_test.cpp`, `firmware/test/paired_host_list_test.cpp`
`firmware/test/pairing_confirmation_test.cpp` and `firmware/test/host_status_test.cpp`.
With the PlatformIO ESP32-S3 toolchain available it can be checked with:

```powershell
& "$env:USERPROFILE\.platformio\packages\toolchain-xtensa-esp-elf\bin\xtensa-esp32s3-elf-g++.exe" -std=c++20 -fsyntax-only firmware\test\navigation_test.cpp firmware\test\usb_probe_test.cpp firmware\test\profile_page_protocol_test.cpp firmware\test\profile_menu_protocol_test.cpp firmware\test\profile_touch_test.cpp firmware\test\tile_state_protocol_test.cpp firmware\test\paired_host_list_test.cpp firmware\test\pairing_confirmation_test.cpp firmware\test\host_status_test.cpp
```

The health and display parsers also have compile-time tests in
`firmware/test/health_protocol_test.cpp` and `firmware/test/display_brightness_test.cpp`.
`firmware/test/header_clock_test.cpp` checks the clock-size protocol and
centering arithmetic; `tests/test_header_clock_font.py` checks the generated
glyph bounds for every time of day and the unavailable-time placeholder.
The latter also tests brightness button steps and range limits;
`firmware/test/tile_render_test.cpp` tests visible tile-state comparison.
`firmware/test/page_cache_test.cpp` contains runtime assertions and must be run
with a host C++20 compiler; `firmware/test/footer_navigation_protocol_test.cpp`
also exercises its transfer acknowledgements, icon checksum and atomic commit.
The `firmware/test/test_local_*.cpp` cases cover local snapshot storage,
manifest/object integrity, activation, cleanup, mount failure, worker behavior,
and interoperability with the host's wire formats. The `local_page_mount`
test specifically verifies that a missing or incorrectly sized LittleFS
partition fails closed without formatting or mounting it.
`-fsyntax-only` does not execute runtime assertions. Device CPU
measurement uses FreeRTOS runtime statistics enabled in `sdkconfig.defaults`;
an existing generated `sdkconfig` may need its corresponding options updated.

The experimental snapshot code and its tests remain in the repository but are
not enabled in the current firmware or desktop build. The LittleFS dependency
remains declared in `firmware/src/idf_component.yml`; firmware uses PSRAM XIP and requires
`CONFIG_SPIRAM_XIP_FROM_PSRAM=y` in the generated board configuration as well
as in `sdkconfig.defaults`. The current partition table reserves an 8 MiB
`dp_pages` LittleFS partition. After `pio run -d firmware -e waveshare_5b`,
run the `littlefs_dp_pages_bin` Ninja target in
`firmware/.pio/build/waveshare_5b` to generate its initialized image. That
target does not flash. The current build does not mount the partition; do not
flash its generated image over existing data. Any migration or initial image
provisioning must be planned for the actual device partition table.

These compile-time tests cover navigation, USB frame parsing and the in-memory
paired-host list and isolated confirmation ordering, not authentication,
persistence, the LVGL interface or hardware. Build the firmware separately as
described in [installation](INSTALLATION.md).

The header clock uses Montserrat Medium under the accompanying OFL license.
The 24 px and 48 px digit sets were exported with `lv_font_conv` 1.5.3 at
nominal sizes 33 and 65, respectively, with 4 bpp, no compression or kerning,
and character range `0x2d,0x30-0x3a`. The 36 px set uses the same converter
and range with FreeType unhinted rendering and `FT_Set_Char_Size(face, 0,
3104, 72, 72)` (48.5 px), instead of the converter's integer pixel-size call.
Its standard `--size 48` value is retained for converter metadata. Recheck
actual glyph bounds after regenerating: nominal size is not glyph height.

Save production firmware binaries in `dist/Firmware` with a descriptive,
unique name. Do not put experimental or diagnostic builds in that directory.

For an experimental page-render comparison, set `PLATFORMIO_BUILD_FLAGS` to
`-DDREAMPAD_RENDER_DIAGNOSTICS=1 -DDREAMPAD_DOUBLE_BUFFER=0 -DDREAMPAD_DRAW_BUFFER_LINES=60`
before building `waveshare_5b`, then repeat with `DREAMPAD_DRAW_BUFFER_LINES=120`.
Unset the variable afterward. Diagnostic logging is disabled in normal builds.
Each committed page logs UI setup time, LVGL refresh time, time spent in the
flush callback, flush count, pixel count and elapsed time from page commit to
refresh completion, in microseconds. The latter is not the time at which the LCD
physically finishes scanning the image. Diagnostic logging may affect timings;
compare identical pages and measure repeatedly. Hardware measurements and visual
verification require permission before flashing.
The accompanying `Page invalidations` line counts LVGL invalidation requests,
explicit full-screen requests and invalidation-buffer overflows during the
measured page commit and refresh. An overflow forces a full-screen invalidation
in the bundled LVGL version; the counts do not identify its source.

For touch-stage diagnostics, enable both `DREAMPAD_RENDER_DIAGNOSTICS=1` and
`DREAMPAD_TOUCH_DIAGNOSTICS=1`. `NAV_TIMING` records device-clock microsecond
timestamps for the first sampled touch, release, request, send, first page
response, page commit, UI setup, refresh, framebuffer swap, two refresh
completions and LVGL refresh completion. A missing timestamp is `-1`.
Measure one navigation at a time without unrelated profile changes: the
protocol does not correlate a response with its initiating navigation request.
Page-index mismatches and timed-out responses are discarded; Home and
configurable footer targets have no corresponding page-index check.
These timestamps neither detect the exact moment of physical contact nor
establish when every pixel becomes visible. Use an external measurement for
physical touch-to-image latency, and do not subtract host-clock timestamps.

For page-loading diagnostics, add `-DDREAMPAD_PAGE_DIAGNOSTICS=1`.
It logs page-cache lookup or transfer time, RAM and SD icon hits, and time
spent reading or writing the SD cache. Read time includes insertion into the
RAM cache; transfer time includes other protocol and UI work. Render diagnostics
also cover page-cache hits. These timings do not measure touch-to-visible latency.
Enabling INFO logging for `dreampad.device_probe` and `dreampad.app` also emits
`DREAMPAD_PERF` records for page encoding, cache-query round trips, transfers
and device-page-request callbacks. Query round trips are measured on the host;
they include USB and device processing, not just the firmware cache lookup.
The host and device timestamps use independent clocks.
Device-triggered navigation starts the page transfer before refreshing the
desktop editor preview. While DreamApp is minimized or hidden in the system
tray, editor preview rendering and its icon loading are deferred; restoring the
window renders the latest selected page once. Device navigation, actions and
profile persistence remain active in the background.
The page cache does not include footer navigation state, which uses a separate
protocol. Any future local page preloading must account for both footer button
appearance and its configured action or destination, with stale-state validation
and refresh after edits or cache eviction.
The current `FOOTER_PRESS` identifies the displayed page but not the committed
footer configuration. An action-only edit can leave the footer appearance unchanged,
and an already queued press can then be interpreted using the new action. Do not
enable experimental prefetch in DreamApp until footer events and configuration
changes can be correlated safely, including during transfers and reconnects.

Normal builds use two LCD-sized RGB565 frame buffers and LVGL direct rendering,
waiting for LCD frame completion before reusing the previous buffer. The mode
was tested on a 5B, but long-running stability still needs validation. It consumes
additional PSRAM and can reduce icon-cache capacity. To build the previous
partial-render mode, set `PLATFORMIO_BUILD_FLAGS` to
`-DDREAMPAD_DOUBLE_BUFFER=0`; its draw buffer defaults to 60 lines.

The Home brightness buttons adjust the value in steps of 10 percentage points.
Each change updates the full-screen software dimming overlay, is reported to
the host and saved; host requests apply and save immediately. Page rendering
compares visible tile properties and updates changed tiles, while an icon with
new pixel data is refreshed separately. These optimizations do not change the
display flush synchronization; their physical responsiveness requires testing
on the device.

`firmware/src/dreampad_logo.bin` is a 300 × 300 little-endian RGB565 rendering
of `desktop/dreampad/assets/dreampad.png`, composited over the offline screen's
`#0b112b` background and embedded by `dreampad_logo.S`.
Regenerate it when that full-size logo changes, preserving those dimensions
and pixel format. The simplified Windows application and tray icon is separate:
edit `desktop/dreampad/assets/dreampad-small.svg`, then run
`python packaging/generate_small_icon.py` to regenerate the multi-size ICO.
The project partition table reserves 2 MiB for the factory
application; previously flashed devices may still have the older 1 MiB table.

`firmware/test/drbg_qemu` is an isolated ESP32-S3 QEMU test project for the
seed-once mbedTLS guard. Its deterministic entropy source is deliberately
insecure: **never flash the test firmware or use it to create keys**. With the
PlatformIO and Espressif QEMU tools installed, build and run it from the
repository root:

```powershell
& "$env:USERPROFILE\.platformio\penv\Scripts\pio.exe" run -d firmware\test\drbg_qemu -e test
if ($LASTEXITCODE -ne 0) { throw "DRBG test build failed" }
$build = (Resolve-Path firmware\test\drbg_qemu\.pio\build\test).Path
& "$env:USERPROFILE\.platformio\penv\Scripts\python.exe" "$env:USERPROFILE\.platformio\packages\tool-esptoolpy\esptool.py" --chip esp32s3 merge_bin --fill-flash-size 8MB -o "$build\qemu-flash.bin" 0x0 "$build\bootloader.bin" 0x8000 "$build\partitions.bin" 0x10000 "$build\firmware.bin"
if ($LASTEXITCODE -ne 0) { throw "DRBG test image creation failed" }
& "C:\Espressif\tools\qemu-xtensa\esp_develop_9.2.2_20260417\qemu\bin\qemu-system-xtensa.exe" -machine esp32s3 -drive "file=$build\qemu-flash.bin,if=mtd,format=raw" -nographic -no-reboot -monitor none
```

Confirm that the emulator prints both `DRBG EARLY HOOK TEST PASS` and
`DRBG TEST PASS`; a zero QEMU exit code alone does not establish that the
test passed. The first marker checks a deterministic DRBG seed and generation
in the test-only `port_start_app_hook` before either scheduler starts, followed
by generation after startup. It requires dual-core FreeRTOS and hardware AES.
The QEMU path may differ by installation. This tests state/error handling and
the tested startup sequence, not hardware entropy quality or peripheral
exclusivity. The hook is not a production entropy integration.

`firmware/test/entropy_hw` is a separate hardware smoke test. It enables the
ESP32-S3 internal entropy source before seeding the isolated DRBG, disables the
source immediately after seeding, and prints a repeated `HW RNG SMOKE PASS`
marker only if generation and subsequent temperature-sensor install, read and
cleanup succeed. The temperature sensor is initialized only after the entropy
source is disabled; the test uses the same range as the application. It never
prints or persists random bytes.
This demonstrates API/lifecycle operation on the board, not entropy quality,
and does not prove ADC/RF exclusivity or detect every peripheral conflict. It is
not production pairing firmware. Build it with PlatformIO, then flash
only its app image at `0x10000` so the existing bootloader, partition table, and
NVS are not overwritten. Use the existing 16 MB single-app partition layout
and restore the normal firmware app after the smoke test.

```powershell
& "$env:USERPROFILE\.platformio\penv\Scripts\pio.exe" run -d firmware\test\entropy_hw -e test
if ($LASTEXITCODE -ne 0) { throw "Hardware entropy test build failed" }
$image = (Resolve-Path firmware\test\entropy_hw\.pio\build\test\firmware.bin).Path
& "$env:USERPROFILE\.platformio\penv\Scripts\python.exe" "$env:USERPROFILE\.platformio\packages\tool-esptoolpy\esptool.py" --chip esp32s3 --port COM3 -b 460800 write_flash --flash_mode qio --flash_freq 80m --flash_size 16MB 0x10000 "$image"
if ($LASTEXITCODE -ne 0) { throw "Hardware entropy app flash failed" }
& "$env:USERPROFILE\.platformio\penv\Scripts\pio.exe" device monitor -p COM3 -b 115200
```

Only run this on the Waveshare 5_B whose factory app partition starts at
`0x10000`; do not use `pio run -t upload` for this isolated probe because that
also writes the bootloader and partition table. After reading the repeated
smoke-test marker, stop the monitor, build `firmware` with the `waveshare_5b`
environment, and write its `firmware.bin` back to `0x10000` using the same
app-only method. The marker is not a statistical entropy certification.

The separate `test_early` environment moves the seed window into the test-only
pre-scheduler startup hook, checks the scheduler state on both cores, and
reports `HW RNG EARLY SMOKE PASS` with the window duration in microseconds.
Build it using `-e test_early` and select the image under
`.pio\build\test_early`. One board run passed and reported 1,748 microseconds;
this is not a worst-case timing bound. A hang or reset before the marker is a
failure, not evidence of a safe timeout. Obtain explicit
permission and a verified backup before replacing the app; restore and verify
the original afterward. This experiment does not establish exclusive ADC, RF,
RNG or crypto-engine access.

`firmware/test/entropy_characterization` is a separate, test-only device app.
It collects aggregate bit and run counts from 1 MiB of `esp_fill_random`
output in 32 windows, clearing each sample buffer after counting. Only after
the last window is closed does it read ADC1 channel 5 (GPIO6) and start and
stop Wi-Fi in station mode without connecting. The ADC input may be floating;
its reading is not an accuracy test. Confirm GPIO6 is safe for the actual
board and any external wiring before use. This app runs under the scheduler and
does not reproduce the pre-scheduler seed window. On one 5B run, the reader
reported 1,048,576 bytes, 4,194,546 one-bits, 4,196,749 runs, a frequency
p-value of 0.867284 and runs p-value of 0.0913411. The maximum observed window
was 183,788 microseconds. The subsequent ADC reading was 4045 and Wi-Fi started
and stopped. These are single-run observations, not timing bounds or proof of
exclusive peripheral access.

Several flash attempts failed due to USB serial disconnects before the test
image was successfully written and verified. After the successful test, the
complete original app partition and unchanged NVS were verified against backups
and the original app answered its USB probe.

The Wi-Fi and PHY NVS settings must both be disabled in the generated
`sdkconfig.test`, as required by the app's compile-time check. Do not initialize
NVS or use a blanket upload. Before any authorized app-only flash, inspect the
actual partition table, make and verify a full factory-app backup, and arrange
unconditional restoration and verification, including after test failures.
Preserve the backup if restoration or verification fails.

```powershell
& "$env:USERPROFILE\.platformio\penv\Scripts\pio.exe" run -d firmware\test\entropy_characterization -e test -j 2
if ($LASTEXITCODE -ne 0) { throw "Characterization build failed" }
& "$env:USERPROFILE\.platformio\penv\Scripts\python.exe" firmware\test\entropy_characterization\analyze.py --port COM3
if ($LASTEXITCODE -ne 0) { throw "Characterization failed" }
```

The reader is for an already-running test app. It evaluates frequency and runs
at significance level 0.01; an inapplicable runs test or a failed check is
reported as failure. These tests are diagnostics of hardware RNG output,
not estimates of raw-source min-entropy, certification, or proof of ADC/RF
exclusivity. A passing result must not be used to enable pairing.

The `test_qemu` and `test_early_qemu` environments skip the temperature-sensor
check because the current emulator does not complete it. They report `QEMU`
markers and exist only to exercise the two startup paths in emulation. **Never
flash those images or use their emulated randomness for keys.** They do not
validate actual hardware entropy, temperature behavior, timing or watchdogs.
Build them with `pio run -d firmware\test\entropy_hw -e test_qemu -e test_early_qemu`,
merge each image as in the DRBG QEMU example using its own build directory and
`--fill-flash-size 16MB`, then run each in QEMU. Expect respectively
`QEMU RNG SMOKE PASS` and `QEMU RNG EARLY SMOKE PASS`; both tests keep running
and must be stopped after reading the marker.

`firmware/test/tls_qemu` is an isolated TLS 1.2 transport experiment. It uses a
public, test-only server key and a QEMU-only entropy source; it is not pairing
firmware and must never be flashed or used to create credentials. It trusts the
public test certificate and verifies its server name during the handshake, then
also checks its exact fingerprint before exchanging encrypted PING/PONG over
the emulated UART. This is not a production trust or pairing mechanism. It does not verify a
client certificate or implement physical confirmation, persistence, session
binding or action dispatch.

Build and merge the QEMU image:

```powershell
& "$env:USERPROFILE\.platformio\penv\Scripts\pio.exe" run -d firmware\test\tls_qemu -e test
if ($LASTEXITCODE -ne 0) { throw "TLS QEMU test build failed" }
$build = (Resolve-Path firmware\test\tls_qemu\.pio\build\test).Path
& "$env:USERPROFILE\.platformio\penv\Scripts\python.exe" "$env:USERPROFILE\.platformio\packages\tool-esptoolpy\esptool.py" --chip esp32s3 merge_bin --fill-flash-size 8MB -o "$build\qemu-flash.bin" 0x0 "$build\bootloader.bin" 0x8000 "$build\partitions.bin" 0x10000 "$build\firmware.bin"
if ($LASTEXITCODE -ne 0) { throw "TLS QEMU image creation failed" }
```

In one PowerShell terminal, start QEMU and wait for its one serial connection:

```powershell
& "C:\Espressif\tools\qemu-xtensa\esp_develop_9.2.2_20260417\qemu\bin\qemu-system-xtensa.exe" -machine esp32s3 -drive "file=$build\qemu-flash.bin,if=mtd,format=raw" -nographic -no-reboot -monitor none -serial tcp:127.0.0.1:5566,server=on,wait=on
```

In a second terminal, run the Python client:

```powershell
& "$env:USERPROFILE\.platformio\penv\Scripts\python.exe" firmware\test\tls_qemu\host_tls_test.py --host 127.0.0.1 --port 5566
```

The test passes only if the client reports `TLS QEMU TEST PASS`. QEMU exits
after the single exchange. This validates protocol/API interoperability over
the emulator's serial stream, not the physical board, USB CDC, TLS pairing or
entropy quality.

To check hostname rejection, start a fresh QEMU instance as above, then run:

```powershell
& "$env:USERPROFILE\.platformio\penv\Scripts\python.exe" firmware\test\tls_qemu\host_tls_test.py --host 127.0.0.1 --port 5566 --server-name wrong.invalid
```

The client must exit with an error reporting certificate verification and a
hostname mismatch, without reporting `TLS QEMU TEST PASS`. Stop that QEMU
instance afterward; an aborted handshake may leave it waiting.

`firmware/test/tls_exporter_qemu` is a separate, test-only TLS 1.2 exporter
interoperability experiment. It sends its derived value over the test TLS
connection for comparison. **Never flash it, use its test certificate for
trust, or use its exporter output as a pairing code or key.** Its dependencies
are separate from the desktop application. For example, with PlatformIO Python:

```powershell
$venv = "$env:TEMP\dreampad-tls-exporter-venv"
& "$env:USERPROFILE\.platformio\python3\python.exe" -m venv $venv
if ($LASTEXITCODE -ne 0) { throw "Virtual environment creation failed" }
& "$venv\Scripts\python.exe" -m pip install -r firmware\test\tls_exporter_qemu\requirements.txt
if ($LASTEXITCODE -ne 0) { throw "Test dependency installation failed" }
& "$env:USERPROFILE\.platformio\penv\Scripts\pio.exe" run -d firmware\test\tls_exporter_qemu -e test
if ($LASTEXITCODE -ne 0) { throw "Exporter test build failed" }
$build = (Resolve-Path firmware\test\tls_exporter_qemu\.pio\build\test).Path
& "$env:USERPROFILE\.platformio\penv\Scripts\python.exe" "$env:USERPROFILE\.platformio\packages\tool-esptoolpy\esptool.py" --chip esp32s3 merge_bin --fill-flash-size 8MB -o "$build\qemu-flash.bin" 0x0 "$build\bootloader.bin" 0x8000 "$build\partitions.bin" 0x10000 "$build\firmware.bin"
if ($LASTEXITCODE -ne 0) { throw "Exporter QEMU image creation failed" }
```

In another terminal, with `$build` set to the same build directory, start QEMU:

```powershell
& "C:\Espressif\tools\qemu-xtensa\esp_develop_9.2.2_20260417\qemu\bin\qemu-system-xtensa.exe" -machine esp32s3 -drive "file=$build\qemu-flash.bin,if=mtd,format=raw,snapshot=on" -nographic -no-reboot -monitor none -serial tcp:127.0.0.1:5566,server=on,wait=on
```

Run the client from the first terminal:

```powershell
& "$venv\Scripts\python.exe" firmware\test\tls_exporter_qemu\host_exporter_test.py --ports 5566
```

Expect `TLS EXPORTER QEMU PASS`. Two fresh QEMU instances on different ports
can be tested together with `--ports 5566 5567` to check the values differ
between sessions. For negative tests, start a fresh instance and add either
`--wrong-label` or `--empty-context`: the client must fail with
`TLS exporter mismatch`. QEMU uses test-only entropy; these are not pairing,
physical USB or entropy-quality tests. The experiment was run with Python
3.11.7, not the desktop application's Python 3.12.

`firmware/test/tls_mutual_qemu` tests client-certificate verification and a
pre-provisioned client fingerprint. It is not first-time pairing or production
firmware. **Never flash it or use its generated credentials outside this test.**
Use the isolated `$venv` and test dependencies from the exporter instructions:

```powershell
& "$venv\Scripts\python.exe" firmware\test\tls_mutual_qemu\generate_test_credentials.py
if ($LASTEXITCODE -ne 0) { throw "Test credential generation failed" }
& "$env:USERPROFILE\.platformio\penv\Scripts\pio.exe" run -d firmware\test\tls_mutual_qemu -e test
if ($LASTEXITCODE -ne 0) { throw "Mutual TLS test build failed" }
$build = (Resolve-Path firmware\test\tls_mutual_qemu\.pio\build\test).Path
& "$env:USERPROFILE\.platformio\penv\Scripts\python.exe" "$env:USERPROFILE\.platformio\packages\tool-esptoolpy\esptool.py" --chip esp32s3 merge_bin --fill-flash-size 8MB -o "$build\qemu-flash.bin" 0x0 "$build\bootloader.bin" 0x8000 "$build\partitions.bin" 0x10000 "$build\firmware.bin"
if ($LASTEXITCODE -ne 0) { throw "Mutual TLS QEMU image creation failed" }
```

The generator refuses to overwrite an existing
`firmware/test/tls_mutual_qemu/.pio/test-credentials` directory. Credentials
and compiled image must come from the same generation. As in the exporter
test, run QEMU with that `$build` directory, `snapshot=on` and port 5566.
For each of the four cases, start a **fresh** QEMU instance and run:

```powershell
& "$env:USERPROFILE\.platformio\penv\Scripts\python.exe" firmware\test\tls_mutual_qemu\host_mutual_test.py --port 5566 --case approved
```

Repeat with `--case unknown`, `--case untrusted` and `--case missing`; each
must print `TLS MUTUAL QEMU PASS` for its case. The latter three cases pass
only when the server emits the expected refusal. This validates pre-provisioned
test identities over emulated UART, not initial trust, hardware USB, durable
credentials, user confirmation or action authorization.

Two additional test environments investigate certificate dates. `test_expired`
uses the default disabled date checks and pins the expired test certificate; it
is expected to **accept** that certificate with `--case expired` and print
`TLS MUTUAL QEMU OBSERVED`, not a production security pass. `test_time` enables
date checks and sets a fixed 2026 clock for QEMU only. With this environment,
`--case approved` must pass and `--case expired_rejected` must report a pass
only after the server reports the expired-certificate verification flag.
Build and merge the selected environment as above, replacing `-e test` and the
build directory with `test_expired` or `test_time`; use a fresh QEMU instance
for every case. The fixed test clock does not solve trustworthy time on hardware.

Two other environments exercise the guarded DRBG callback: build and merge
`test_drbg` and run `--case approved`, then build and merge
`test_drbg_failure` and run `--case rng_failure`, each with a fresh QEMU
instance and the credentials used for that build. Both cases must report
`TLS MUTUAL QEMU PASS`. The second deliberately invalidates the generator
before the handshake and requires the expected server error. These variants
use deterministic, insecure test entropy; never flash them or generate real
keys with them. They do not prove all cryptographic random paths are guarded or
validate hardware entropy, session-bound pairing, or cross-device persistence.

`firmware/test/paired_host_nvs_qemu` tests the paired-host and display brightness NVS adapters.
The test modifies its emulated flash, intentionally stores malformed records,
and must **never be flashed to the board**. Build a fresh QEMU image and boot
the same image three times to test persistence and individual removal:

```powershell
& "$env:USERPROFILE\.platformio\penv\Scripts\pio.exe" run -d firmware\test\paired_host_nvs_qemu -e test
if ($LASTEXITCODE -ne 0) { throw "NVS test build failed" }
$build = (Resolve-Path firmware\test\paired_host_nvs_qemu\.pio\build\test).Path
& "$env:USERPROFILE\.platformio\penv\Scripts\python.exe" "$env:USERPROFILE\.platformio\packages\tool-esptoolpy\esptool.py" --chip esp32s3 merge_bin --fill-flash-size 8MB -o "$build\qemu-flash.bin" 0x0 "$build\bootloader.bin" 0x8000 "$build\partitions.bin" 0x10000 "$build\firmware.bin"
if ($LASTEXITCODE -ne 0) { throw "NVS QEMU image creation failed" }
```

Run this command three times without recreating the image:

```powershell
& "C:\Espressif\tools\qemu-xtensa\esp_develop_9.2.2_20260417\qemu\bin\qemu-system-xtensa.exe" -machine esp32s3 -drive "file=$build\qemu-flash.bin,if=mtd,format=raw" -nographic -no-reboot -monitor none -serial stdio
```

The expected markers, in order, are `PAIRED_HOST_NVS_FIRST_BOOT_PASS`,
`PAIRED_HOST_NVS_RESTART_PASS` and `PAIRED_HOST_NVS_REVOCATION_PASS`.
Recreate the image before repeating the test. This is not a power-loss test,
an authenticated registry, or production pairing.
