# Architecture and implementation status

## Hardware evidence

The [Waveshare documentation](https://www.waveshare.com/wiki/ESP32-S3-Touch-LCD-5)
distinguishes the 800 × 480 model from the **5B**, which is 1024 × 600.
The 5B has ESP32-S3-WROOM-1-N16R8, 16 MB flash, 8 MB PSRAM, RGB LCD,
I²C touch and CH422G expansion. GPIO 19/20 are USB D−/D+; screen and
touch use numerous other pins listed in the vendor documentation. Use the vendor
5B example and schematic to verify timings, touch controller, reset and backlight;
do not assume that another Waveshare board's pinout applies.

The [Espressif ESP32_Display_Panel component](https://components.espressif.com/components/espressif/esp32_display_panel)
lists the 5B as supported. The [esp_lvgl_port component](https://components.espressif.com/components/espressif/esp_lvgl_port)
supports LVGL 8 and 9. Their combined integration on this board with LVGL 9 and
ESP-IDF 5.4 builds the current LVGL 9 interface. Startup, touch, the earlier
three-page demo and horizontal swipe have been checked on a 5B; the new
disconnected and Home screens still require hardware verification.
Longer-term stability and performance remain unverified.

An RGB565 frame is 1,228,800 bytes; two frames use 2,457,600 bytes before
LVGL buffers, assets and other allocations. PSRAM bandwidth requires
measurements on real hardware. The vendor's LVGL 8
performance numbers do not establish LVGL 9 performance.

## Target architecture (proposed, not implemented except as noted)

```mermaid
flowchart LR
  F[Foreground window] --> M[Profile matching: implemented]
  U[Profile editor: partial] --> P[Local JSON: implemented]
  M --> D[Desktop domain and event bus: planned]
  P --> D
  D --> X[Profile extension packages: experimental; general plugin host: planned]
  D --> C[Authenticated transport: planned]
  C <--> T[Device transport: planned]
  T --> S[Profile and state service: planned]
  S --> V[LVGL 9 UI: planned]
  V --> B[5B LCD and touch demo: basic hardware test]
  S --> H[USB HID: planned]
  T --> O[Signed OTA and rollback: planned]
```

The desktop should isolate domain/profile logic from Qt view models, Windows
foreground detection, persistence, transports and plugins. The device should
isolate board support, display/touch, LVGL task, state and communications from
HID and OTA. Serialize LVGL access through its owner task; marshal callbacks
into it. Apply bounded queues and explicit payload/asset limits; do not promise
unlimited buttons or 100 screens without measured storage and memory budgets.

## Repository

```text
desktop/dreampad/   current profile model, Windows integration and Qt UI
firmware/           PlatformIO ESP-IDF LCD/touch and navigation demo
tests/              current Python tests
.github/workflows/  desktop CI
```

The firmware uses PlatformIO with ESP-IDF 5.4, C++20, LVGL 9.2.2 and
ESP32_Display_Panel 2.0.0. The current demo uses one LVGL-owning task,
two RGB565 frame buffers in PSRAM with LVGL direct rendering, and the 5B board
definition. The previous partial draw buffer mode remains available via a build
flag; long-running double-buffer stability is not yet established.
The current firmware build excludes the experimental snapshot worker and local
navigation while retaining PSRAM XIP and the adaptive RAM page cache. The desktop
selects up to 12 page descriptions using usage statistics and prefetches them
when the connection is idle. Icons occupy a separate, limited cache, so 12
descriptions do not imply 12 fully cached pages. The partition table still
reserves the 8 MiB `dp_pages` partition; this build does not mount, modify or
format it. A normal firmware build does not flash the device.
The firmware has a disconnected logo screen, a ten-tile Home page and a 20-slot profile display grid; the
navigation model has a compile-time boundary test for 100 pages, not 100
fully populated device screens. Display timing, responsiveness and memory use
need further on-device validation.
An experimental, unauthenticated USB serial ping/pong probe has been tested
between the desktop and a 5B, including reconnection. The experimental
display-only page transfer and device-initiated navigation were tested on a 5B.
Experimental profile extension packages can be installed from a local ZIP or a
configured marketplace catalog. They use the existing integration-script
protocol and do not provide a sandbox or a general plugin host. The separate
marketplace service supports manually reviewed free profile packages; it is
not yet deployed to the NAS.

## Current profile format

The file is UTF-8 JSON, replaces the whole profile collection on import, and is
versioned independently of the proposed wire protocol. A process lock in the
local profile directory prevents simultaneous current instances from editing it;
older versions do not respect that lock. Each executable basename
may belong to at most one profile, case-insensitively. Profile IDs are unique;
button and page IDs are unique within each profile. Versions 1 to 17 migrate to version 18;
profiles without an `enabled` or `auto_switch` field default to true.
Legacy Default profiles are renamed Home. Existing profiles already named Home
are renamed Home (copy), with a numbered suffix if needed, without changing their contents.
On load, older Default pages are converted to ten positions and excess
buttons, including the former clock and volume shortcuts, move to later pages.
All button records and existing pages are preserved. This change is saved
atomically. Each migration first writes a uniquely named backup beside the profile file.
Page IDs are persisted during migration.
The legacy Default profile receives an empty computer-health page in position 2; its
previously selected page and all later pages are preserved. Versions before 4 select page 1.
Version 2 button order is preserved when assigning 20 consecutive positions per page.
For versions 3–17, slots 21–32 move to a new continuation page immediately after
the original page, without changing its ID or the selected page identity.
Older application versions cannot read version 18; concurrent old instances must be closed before
editing to avoid overwriting the migrated file.

```json
{
  "schema_version": 18,
  "profiles": [
    {
      "id": "example",
      "name": "FreeCAD",
      "enabled": true,
      "auto_switch": true,
      "executables": ["freecad.exe"],
      "selected_page_index": 0,
      "buttons": [
        {"id": "fit", "name": "Fit", "description": "Fit view",
         "color": "#0078D4", "icon": "C:\\icons\\fit.png", "shortcut": "V, F",
         "action_type": "macro", "script_path": "", "application_path": "", "folder_path": "", "url": "",
         "target_profile_id": "", "target_page_id": ""}
      ],
      "pages": [{
        "id": "views-page",
        "name": "Views",
        "kind": "buttons",
        "slots": [
          "fit", null, null, null, null, null, null, null,
          null, null, null, null, null, null, null, null,
          null, null, null, null
        ]
      }]
    }
  ]
}
```

The desktop editor scopes the button list and presets to the selected page.
Each named page has exactly 20 ordered slots, each either null or a button ID.
Only the first ten slots may be occupied on the Home profile's `home` page.
The `health` page kind reserves an empty page for computer statistics.
Both special pages can be reordered; schema 10 records Home explicitly and
migrates the former first Default page to the `home` kind. Transferring special
pages in non-legacy positions requires `profile-menu-v1` firmware.
Every button must appear in exactly one slot. Empty pages and empty positions are
preserved. Moving a button to an occupied slot swaps the two; moving to an empty
slot leaves the original slot empty. The desktop stores the page model; the
device displays one transferred page at a time.
Navigation buttons refer to a profile ID and page ID, not a mutable page index.
The host resolves the target against current enabled profiles at press time;
deleted targets are rejected. A temporary display override prevents automatic
profile switching from immediately undoing navigation and ends when the
foreground profile changes. Other actions still require the active profile.

Button shortcuts are stored as text and validated on execution. Icons are paths, not
embedded image data; exporting JSON does not copy files and paths may not work
on another computer. The desktop preview reads local custom PNGs, resolving relative
paths against the profile file's directory, enforces file-size and dimension
limits and reports load errors. Built-in default icons are rendered locally for
actions without custom icons, with their names, and do not require changes to
stored profiles. The clock remains a live widget. Older firmware without icon
transfer support receives named actions as text, with a status message. A
nonempty button name normally takes precedence over a custom icon; built-in
icons render the name into the image, and an integration script may supply a
dynamic icon override.
The installed `assets/icons` directory provides a browsable, generated PNG
library. Recognized keyboard chords select specific icons unless an explicit
icon is stored; bundled selections use stable `dreampad:` references instead of
machine-specific paths. Regenerate the source artwork with
`python -m dreampad.generate_default_icons`. Media shortcuts use Windows virtual keys;
play/pause is a toggle, not separate playback commands.
The keyboard-action selector stores ordinary Windows virtual-key shortcuts in
the existing shortcut field. Standalone brightness and microphone actions use
reserved shortcut values and run off the UI thread after the same device-action
and foreground checks. Brightness uses a timeout-bounded WMI PowerShell
operation for compatible displays; microphone mute uses the default Core Audio
capture endpoint. Hardware-specific Fn keys and unsupported external monitors
are not emulated.
Buttons can select a shortcut, bounded macro, script, stateful integration script,
website, window layout, application, system folder, arbitrary folder or clock.
Version 16 adds the URL field; older profiles remain readable. Window layouts and
integration states are persisted separately per profile and button and are not
included in profile exports. Application paths refer to local `.exe` or `.lnk`
files; Windows executes shortcuts including their stored arguments and working
directory, so they must be trusted. Selected application icons are copied into
the local icon directory as PNGs, not embedded in exported profiles.

Disabled profiles remain in JSON and the editor but are excluded from matching,
device profile lists, page transfers and action execution. Availability changes
are rejected during page transfer. The device holds one displayed page and can
cache icons, so disabling a profile does not guarantee reclaiming cached memory.
An enabled profile with `auto_switch` false still matches the foreground for
action safety, but focusing it does not automatically change the displayed page.
Manual selection is unaffected; the setting also applies to the Home fallback.
Legacy system-folder actions remain supported but are not offered for new buttons.
Version 14 migrates text-only folder actions to the bundled `dreampad:folder`
icon, moving their labels into descriptions while preserving custom icons and
colors. The icon reference is resolved from the installed package, not the
profile directory, so exported profiles do not depend on a local PNG path.
Version 15 recovers folder names from those descriptions without deleting the
descriptions. The desktop renders the name into the icon's pixel data for both
preview and transmission, preserving compatibility with existing icon firmware.
With `icon-background-v1`, icon buttons retain their touch targets but hide their
background and border; the desktop composites icon transparency against the
current screen theme and refreshes the displayed page after theme changes.
Older firmware continues using the stored button color for icon backgrounds.
The host activates long events with `DREAMPAD/1 TILE_EVENTS <nonce> 1`.
Compatible firmware emits `DREAMPAD/1 TILE_LONG <nonce> <transfer> <slot>` for
a one-second hold on a state-marked tile and suppresses the corresponding
short press. `DREAMPAD/1 TILE_STATE <nonce> <transfer> <slot>
NONE|EMPTY|READY|BUSY|ERROR|CONFIRM` updates its badge without retransferring
the page. The current transfer ID and session nonce guard these messages but
do not authenticate them. A page commit clears badges; the host resynchronizes
them after transfer or reconnect. Stateful actions are blocked on older firmware.
Integration icon changes currently require retransmitting the displayed page.

## Experimental USB connectivity probe

The desktop opens a manually selected serial port and sends
`DREAMPAD/1 PING <32 lowercase hexadecimal nonce>` followed by LF.
The firmware responds with `DREAMPAD/1 PONG <nonce>`, followed by
`DREAMPAD/1 STAT <nonce> <uptime_s> <internal_free> <internal_total> <psram_free> <psram_total>`
`DREAMPAD/1 INFO <nonce> <firmware_version> <temperature_tenths_or_dash>` and
`DREAMPAD/1 CAPS <nonce> page-v1 page-nav-v1 page-flow-v1 tile-press-v1 icon-raw-v1 icon-bulk-v1 icon-fit-v1 clock-v1 theme-v1 home-v1 health-v1 profile-menu-v1 home-nav-v1 profile-grid-v1 grid-20-v1 page-menu-v1 page-display-v1 header-clock-size-v1 icon-background-v1 tile-long-v1 tile-state-v1 display-dim-v1 device-health-v1 footer-nav-v1 footer-state-v1 [icon-cache-v1|icon-cache-v2] [icon-sd-v1] [page-cache-v1]`
on its USB Serial/JTAG secondary console. A dash indicates an unavailable chip
temperature. The desktop accepts up to 64 capability names in a line of at most
1024 bytes; each name must contain 1–24 lowercase letters, digits or hyphens.
Firmware advertising `header-clock-size-v1` accepts
`DREAMPAD/1 HEADER_CLOCK_SIZE <nonce> 50|75|100` and responds with
`DREAMPAD/1 HEADER_CLOCK_SIZE_STATE <nonce> <size>`. DreamApp stores the
preference and resends it after reconnect; it does not send this command to
firmware without the capability. The nonce correlates requests and replies.
The internal ESP32-S3 sensor uses the -10 to 80 °C range and is
not an ambient sensor or a thermal safety mechanism; see
[Espressif's sensor documentation](https://docs.espressif.com/projects/esp-idf/en/v5.4/esp32s3/api-reference/peripherals/temp_sensor.html).
The explicitly maintained `0.1.0-dev` version is not a unique build identifier.
The INFO frame was tested on a 5B; temperature accuracy was not independently
calibrated. Memory values are bytes in the
8-bit-capable internal and PSRAM heaps, respectively, and uptime is seconds
since boot. Firmware logs can be interleaved as separate lines. The desktop
accepts one bounded, validated STAT and INFO each only after their matching PONG, clears stale
telemetry after three seconds, and closes the port after a three-second
heartbeat timeout. Old firmware still answers PING but may not provide telemetry
or INFO; old clients still accept PONG and ignore additional frames. The nonce matches replies to
requests; it does **not** authenticate the device or protect against a
malicious local peer. Telemetry has been tested on a 5B, including reconnect.
The desktop may send the selected page only when the matching firmware advertises
`page-v1`. The transfer is a bounded sequence of `PAGE_BEGIN`, `TILE`, and
`PAGE_COMMIT` lines, followed by a matching `PAGE_OK` acknowledgement. It carries
page/button labels and colors, and optionally pre-rendered icons; shortcuts,
executable actions, and original files are never transmitted or executed. Normal button pages require
`grid-20-v1` and a `G` marker after the page title in `PAGE_BEGIN`. New firmware
rejects unmarked grid transfers from older applications; new applications reject
older firmware rather than displaying a mismatched layout.
A valid commit updates the 20-slot
LVGL display. Heartbeats and page transfers are serialized so the firmware's
active nonce cannot change during a transfer. With `page-flow-v1`, the desktop
waits for `PAGE_NEXT <nonce> <transfer_id> <sequence>` after `PAGE_BEGIN` and
each `TILE` before sending the next frame. For `icon-raw-v1`, an icon-only
`TILE` carries `I` and an eight-digit CRC32, followed by ordered `ICON_DATA`
frames containing a slot, byte offset and up to 64 hex-encoded RGB565 bytes.
With `icon-fit-v1`, the desktop fits the PNG within the tile interior without
distorting its aspect ratio, and composites it onto the tile color. Images are
204 × 74 RGB565 pixels for Home and 98 × 80 for the regular grid. Empty slots
are hidden. The firmware stages icon data in PSRAM, requires all bytes and the CRC
before commit, then copies the page to a separate display buffer. Each data
frame is acknowledged; the inactivity timeout is refreshed on progress.
When `icon-bulk-v1` and `page-flow-v1` are advertised, the client instead sends
`ICON_BLOB <nonce> <transfer_id> <slot> <offset> <length>` followed by LF and
exactly `length` raw RGB565 bytes (1–1024). An acknowledgement follows the
complete block, not its header. Raw bytes are never interpreted as protocol
lines. An incomplete transfer expires without changing the displayed page.
With `icon-cache-v1`, each icon tile is followed by `ICON_REF <nonce>
<transfer_id> <slot> <sha256>`; its matching `PAGE_NEXT` ends in `HIT` or
`MISS`. On a hit the device copies the cached pixels to staging and the client
skips the blocks; on a miss the device checks both SHA-256 and CRC32 before
caching the complete image. A checksum failure returns `PAGE_ERROR <nonce>
<transfer_id> icon-checksum` and aborts the transaction. An incomplete or
invalid page at commit returns `PAGE_ERROR <nonce> <transfer_id> invalid-page`.
Firmware may advertise `icon-cache-v2` over USB.
Compatible clients then replace the icon `TILE` and `ICON_REF` pair with
`ICON_TILE <nonce> <transfer_id> <slot> <color> <crc32> <sha256>`, which has
one `PAGE_NEXT` with `HIT` or `MISS`. Integrity checks and miss handling are
unchanged. USB also advertises `icon-cache-v1` for older clients. For a full page of 20 cached
icons, the USB flow requires 22 page frames instead of 42, including begin and
commit. Compact USB cache hits and misses require hardware validation.
The LRU cache holds at
most 128 icons in PSRAM, leaves a memory reserve, and is omitted from capabilities
if allocation fails. On supported 5B hardware, an optional FAT32-formatted microSD
card adds `icon-sd-v1`: after a RAM miss, cached pixels are checked against the
full SHA-256 and CRC32 before use. Valid newly received icons are written
synchronously to `/sdcard/DPCACHE`; at most 4096 files are created. Filenames use
a short digest prefix, so collisions and damaged files cause a cache miss rather
than incorrect pixels; existing files are not overwritten. The card is never
formatted by firmware. Missing, full, unreadable or damaged storage falls back
to transfer from the desktop. This stores icons, not pages. A FAT32 card was
tested on a 5B, including reads after restart; exFAT is not supported.
Checksums are not authentication.
USB `page-cache-v1` adds `PAGE_LOAD <nonce> <transfer> <content_key>`.
The device retains up to 12 volatile page descriptions and resolves every icon
from the existing RAM/SD icon caches before returning `PAGE_HIT` and `PAGE_OK`.
On `PAGE_MISS` the client sends the full page with the same transfer ID.
Descriptions do not survive restart and missing icon data causes a miss.
The optimization has not been timed independently on hardware.
The desktop requires `icon-fit-v1` when sending icons, so firmware without it
must be updated; text-only pages do not require this capability. The bulk and cache extensions have been used on a
5B; no quantitative hardware timing is claimed.
The `clock-v1` capability permits a `TILE` payload of `C` for a non-clickable
clock. The host sends `DREAMPAD/1 TIME <nonce> HH:MM:SS` in local time after
the matching heartbeat. The device advances it using a monotonic tick and
discards it after the host session ends. With `theme-v1`, the desktop sends
`DREAMPAD/1 THEME <nonce> light|dark` to match its resolved theme. The logo screen appears after USB is
absent for one second or after 15 seconds without host traffic; an active page
transfer counts as traffic. Both screen and clock require compatible firmware
and have not yet been verified on hardware.
With `home-v1`, `PAGE_BEGIN` adds `H` after the title for the Home page,
which permits slots 0–9 only. The host synchronizes the local date using
`DATE <nonce> YYYY-MM-DD`, and the default audio endpoint with
`VOLUME <nonce> <transfer_id> <0..100|-1> <enabled> <muted>`.
The device emits `VOLUME_SET <nonce> <transfer_id> <0..100>` for level changes.
The desktop additionally sends `VOLUME_MUTE_READY <nonce> <transfer_id>`;
compatible firmware enables mute and emits `VOLUME_MUTE <nonce> <transfer_id>
<0|1>` to request the desired mute state. Older firmware ignores the readiness
frame, and older desktops do not enable the mute button.
The Home volume controls use bundled ARGB icons generated from the desktop
library by `python firmware/generate_volume_icons.py`; the mute control changes
its icon according to the reported mute state.
The desktop checks the displayed page, current foreground profile, connection,
modal state and action opt-in before changing Windows volume via Core Audio.
Both peers are unauthenticated; these checks do not authenticate the device.

With `health-v1`, `PAGE_BEGIN` uses `M` for an empty computer-health page.
With `device-health-v1`, `DEVICE_HEALTH <nonce> <transfer> <mask>` selects
CPU, heap and SD metrics using bits 0–2. The device accepts it only for the
displayed health-page transfer. CPU is an approximate dual-core measurement
from FreeRTOS idle runtime deltas; heap usage excludes non-heap allocations.
SD capacity is refreshed at most every 30 seconds. This path is not yet
hardware-verified. `display-dim-v1` uses `DISPLAY_BRIGHTNESS <nonce> <20..100>`
and `DISPLAY_BRIGHTNESS_STATE <nonce> <20..100>` for volatile software dimming.
After the matching page acknowledgement, the desktop samples only enabled
metrics and sends `HEALTH <nonce> <transfer> <enabled_mask> <valid_mask>
<cpu_tenths_percent> <ram_used_MiB> <ram_total_MiB> <gpu_used_MiB>
<gpu_total_MiB> <rx_KiB_s> <tx_KiB_s> <disk_count>`, followed by
`HDISK <nonce> <transfer> <index> <hex_utf8_mount> <used_MiB> <total_MiB>`
for each local mounted disk. The masks use bits 1, 2, 4, 8 and 16 for CPU, RAM,
GPU, network and disks respectively. Missing measurements are invalid rather
than valid zeroes. A sample is limited to 64 mounts and 128 UTF-8 bytes per
mount. Changing pages stops collection before starting a transfer; an error or
disconnect stops collection until a page is acknowledged again. The device
ignores frames for other displayed transfer IDs. GPU memory uses an
asynchronous, timeout-limited NVIDIA `nvidia-smi` query. The protocol is not
authenticated. USB transfer and visible display were checked on a 5B;
longer-term reliability remains unverified.
The client refuses icon-only pages on older firmware. Older firmware uses slower paced
transfers instead. A fresh heartbeat is sent between prolonged transfers. USB
transfer is unauthenticated: the nonce correlates frames but
does not authenticate either peer or protect against a malicious local peer.
The optional desktop action mode deliberately accepts this risk and is disabled
by default; it does not provide a trust or authorization boundary. The text page
transfer and the original icon transfer were tested on a 5B.
Firmware advertising `page-nav-v1` sends `DREAMPAD/1 PAGE_REQUEST <nonce>
<displayed_transfer_id> <target_page_index>` for adjacent pages. The desktop
checks the current session, last acknowledged transfer, profile snapshot and
page bounds before saving the selection and transferring the requested page.
Navigation needs an active connection; the USB page cache accelerates repeated
transfers but does not provide local navigation.
With `footer-nav-v1`, the desktop configures two additional bottom-bar buttons
using an acknowledged `FOOTER_BEGIN` / `FOOTER_BUTTON` / `FOOTER_ICON` /
`FOOTER_COMMIT` transaction. Each carries a label, enabled state and optional
24 × 24 RGB565 icon; ordered icon chunks are CRC32-checked and the device only
replaces the displayed configuration after a valid commit. A tap reports
`FOOTER_PRESS <nonce> <displayed_transfer_id> <slot>`. The desktop validates
that transfer and the saved profile/page target before persisting the selected
page and sending it. This protocol is unauthenticated and is not an action
authorization boundary.
With `footer-state-v1`, each probe also reports the last committed footer
transfer ID, or `-` after startup. The desktop skips a redundant footer
transfer only if that ID and its locally remembered button configuration still
match; changed settings, a device restart or reconnect cause resynchronization.
Older firmware continues to receive the original footer transfers.
For `page-menu-v1`, the device requests `PAGE_LIST_REQUEST <nonce> <transfer> <offset>`;
the host answers with `PAGE_LIST` and up to eight `PAGE_ITEM` frames using the
same transfer/revision structure as the profile menu. `PAGE_SELECT <nonce>
<transfer> <revision> <index>` is accepted only for the current snapshot.
The host validates the displayed profile and saves the selected page before sending it.

`tile-press-v1` reports a tap as `DREAMPAD/1 TILE_PRESS
<nonce> <displayed_transfer_id> <slot>`. The desktop verifies the acknowledged
page, current action configuration and occupied slot before optionally running
an action, after explicit user opt-in. Touches are suppressed for recognized
gestures or if the displayed page changes during the press. These checks are
not authentication or a security boundary. Reporting was tested on a 5B;
action execution has not yet been tested on hardware.

The desktop's foreground matcher can automatically send the last page selected
for a recognized profile after an application change or compatible-device
connection. Selection is persisted per profile and defaults to page 1 for older
configurations. This behavior is enabled by default and can be disabled in the UI.
Unmatched applications or no active window select the last page of the uniquely
named Home profile for the device. Missing or ambiguous Home names are
reported in the foreground status and do not select a fallback. When automatic
display is enabled, the editor also follows Home when Windows Explorer is foreground and unmatched,
but stays on its current profile for other unmatched applications; for matched
applications it follows the profile unless a modal dialog is open or
name/executable edits have not been saved. Device synchronization remains
independent of that editor deferral. In manual mode the editor selection drives
device display. Compatible firmware offers a paginated profile menu in both
modes; an automatic-mode device selection temporarily overrides the foreground
profile until it changes. The host
uses up to eight entries per page with `profile-grid-v1`, or six for older
`profile-menu-v1` firmware, and checks the transfer and list revision before
accepting device selections. Actions
remain subject to the foreground-profile check even in manual mode.
Firmware with `home-nav-v1` sends `HOME_REQUEST <nonce> <displayed_transfer_id>`;
the host validates the current transfer and sends the configured target in either
mode. By default the target is Home; a desktop setting stores a profile/page ID
pair and rejects unavailable or disabled targets. A
temporary override prevents automatic or manual synchronization from
immediately replacing Home; automatic switching resumes when the foreground
profile changes. Explicit profile selection can also replace the override.

## Proposed profile protocol, not implemented

Versioned JSON messages over an authenticated connection could use the following
envelope; ordering, retries, deduplication and capability negotiation need an
implementation and interoperability tests before it is treated as a contract:

```json
{"version":1,"id":"unique-request-id","type":"profile.activate","payload":{"profile_id":"example"}}
```

The receiver should acknowledge the ID with success or a structured error.
Profile changes should be idempotent and reconnect should resynchronize state.
Commands must not be executed merely because an unauthenticated network peer
sent a message. Pairing, authenticated encryption, authorization, replay
protection, certificate provisioning and recovery need a reviewed design.
Avoid exposing shell execution or an unauthenticated REST API.

## USB pairing and action authorization design (partially prepared)

The first security target is a DreamPad paired with **multiple computers** over
USB. Each computer needs its own revocable identity. Port names, USB descriptors,
PING nonces and firmware version strings are not identities. The current USB
protocol remains explicitly unauthenticated. The separately opted-in desktop
action mode does not implement this pairing design. Authentication is deferred
for the current private-use version; this design is retained for a future
commercial version. A Windows
DPAPI-protected credential storage primitive exists and is tested, but is not
connected to the application or used to authenticate any device.

### Trust boundary

The design must resist an untrusted serial peer or intermediary that reads,
changes, injects or replays USB traffic, assuming that the legitimate devices'
identity keys have not been compromised. Initial pairing needs user confirmation
on the actual device and the computer; merely connecting a cable or receiving a
pairing request must not grant trust.

This first phase does **not** protect against physical extraction of keys from
the board, malicious replacement or modification of its firmware, or malware
running with the Windows user's privileges. The current firmware configuration
does not enable Secure Boot, flash encryption or NVS encryption. Do not enable
eFuses, erase storage or claim hardware-backed key protection as part of this
phase. Review the [ESP-IDF NVS encryption guidance](https://docs.espressif.com/projects/esp-idf/en/v5.4/esp32s3/api-reference/storage/nvs_encryption.html)
before a separate hardware-security and recovery effort.

### Pairing and credential lifecycle

- Pairing must be started by the user and require a separate physical
  confirmation on the device. Pairing is bounded in time, cancellable and
  fails closed on disconnect, restart, rejection or any error.
  An isolated firmware ordering guard models handshake completion, both
  confirmations, timeout, cancellation and invalid event ordering. It does not
  validate or bind a handshake, authenticate the peer, obtain physical input,
  persist credentials or authorize actions. The guard requires the same
  nonzero 32-byte session identifier for confirmation and its
  `ready_to_persist` check; a different identifier fails the attempt. Its caller
  must derive a unique, non-secret identifier from the actual session using a
  reviewed scheme, associate local UI events with that session, authenticate
  peer confirmations, use a monotonic clock and call `begin_persistence`
  immediately before persistence. That consumes the local authorization once;
  `finish_persistence` records only the caller-reported local result, not a
  completed pairing on both peers. The caller must serialize all guard access,
  must not reset it while a write is in flight, and must reconcile potentially
  completed writes after cancellation, timeout or error. A wire-supplied
  identifier alone is not authentication, and a reused identifier defeats
  this ordering check. Keep it
  separate from secrets and short-code derivation. The guard is not connected
  to the running firmware and must not be used as evidence of completed pairing.
- Use a reviewed, interoperable authenticated key-exchange protocol rather than
  inventing cryptography. Each side compares a short authentication value
  derived from the completed handshake transcript and confirms it locally.
  Until both confirmations and key persistence succeed, neither peer is trusted
  and no actions are permitted. The value, length, retry limits and derivation
  require security review and interoperability tests; a bare PIN sent over USB
  is not sufficient.
- The [Noise specification](https://noiseprotocol.org/noise.html) is a candidate
  for evaluation, not an implemented protocol or a security approval. A Noise
  handshake alone does not establish that a previously unknown peer is the
  intended physical device: the out-of-band comparison and identity binding
  remain application responsibilities. Verify maintained, compatible
  implementations and test vectors for both ESP-IDF and Python before choosing
  algorithms, libraries or a wire format. In particular, the published
  [ESPHome Noise-C component](https://components.espressif.com/components/esphome/noise-c/versions/0.1.31/readme)
  documents a packaged build restricted to `NNpsk0`, not a general `XX` build.
  The [Python noiseprotocol project](https://github.com/plizonczyk/noiseprotocol)
  documents Linux-only support, Noise revisions 32/33 and no completed peer
  review. In an isolated Windows/Python 3.12.16 environment, noiseprotocol
  0.3.1 with cryptography 51.0.1 passed one published
  `Noise_XX_25519_ChaChaPoly_SHA256` vector and rejected a replayed and an
  altered message. This is not a security review or an ESP interoperability
  test; neither library is selected for production.
  An isolated ESP-IDF 5.4.0/QEMU ESP32-S3 build of Noise-C 0.1.31 confirmed
   the packaged `NNpsk0` restriction. An experimental build overriding its
   private name-table definition passed one published Cacophony `XX` vector:
   three handshake and three transport messages, with both endpoints running
   in the emulator. This is not a supported component configuration, a
   Python-to-ESP interoperability test, a hardware test or a security review.
   The test uses fixed keys and an intentionally insecure test-only libsodium
   random source; it must not be used for pairing. A separate isolated
   Windows/Python 3.12.10 run of noiseprotocol 0.3.1 with cryptography 51.0.1
   produced the same six ciphertexts and expected handshake hash and rejected
   a replay and an altered message. That comparison did not exercise a live
   Python-to-ESP connection.

  A subsequent isolated live experiment connected Windows/Python 3.11.15
   (`noiseprotocol` 0.3.1, `cryptography` 46.0.5) to an ESP32-S3 QEMU instance
   running ESP-IDF 5.4.0 and Noise-C 0.1.31 with the same experimental
   full-name-table override. A Noise `XX` handshake completed over a local TCP
   connection to the emulated UART; both sides produced the same handshake hash
   and exchanged encrypted messages. Both endpoints rejected a modified
   ciphertext and a replay in that test. The emulator used an intentionally
   deterministic, insecure RNG and fixed test identity; the Python package
   does not officially support Windows. This is not a USB or physical-device
   test, a supported component build, an implementation of pairing, or a
   security review. It does not resolve identity confirmation, entropy,
   persistence or action authorization.

  TLS remains a candidate, not an implemented or approved pairing protocol.
   The isolated `firmware/test/tls_qemu` prototype completed a TLS 1.2
   handshake between ESP-IDF 5.4.0 mbedTLS in QEMU and CPython 3.11.15/OpenSSL
   3.0.11 using `ssl.MemoryBIO` over the emulated UART byte stream. The client
   trusts the static self-signed test certificate, checks the server name during
   the handshake, additionally checks the certificate fingerprint and exchanges
   an encrypted PING/PONG. A wrong server name was rejected during the handshake.
   The certificate and its private key are public test fixtures, not a way to
   establish trust in an unknown physical device. This was a one-way TLS transport test only: the client certificate
   was not authenticated, the test key is public, and QEMU is not a hardware
   entropy test. It did not test USB CDC, production credential storage,
   session-bound user confirmation, a short authentication string, reconnect,
   or actions. Never use the fixture key or QEMU randomness for product
   credentials.

   A separate `firmware/test/tls_exporter_qemu` experiment exercised a TLS 1.2
   RFC 5705 exporter with the pinned ESP-IDF 5.4.0 mbedTLS export callback and
   Windows CPython 3.11.7 using pyOpenSSL 25.3.0/cryptography 46.0.5. Both
   endpoints produced matching 32-byte values in two fresh sessions; the two
   values differed. A different label or an empty context instead of no context
   produced a mismatch. The test deliberately sends the exporter output inside
   its TLS connection for comparison: this output is therefore exposed to the
   peer and must never be used as a real pairing code, channel secret or key.
   The test uses public credentials and QEMU entropy, does not verify client
   identity or USB CDC, and does not establish a production-safe SAS design.
   It also does not test the target Python 3.12, renegotiation, resumption,
   cross-process persistence or hardware.

   The separate `firmware/test/tls_mutual_qemu` experiment tested known
   identities using TLS 1.2: the client verifies a test server certificate and
   hostname, while the ESP-IDF/QEMU server requires a client certificate from
   a disposable test CA and checks its SHA-256 certificate fingerprint before
   reading application data. An approved client completed PING/PONG. The
   server rejected a missing certificate, an untrusted issuer and another
   certificate signed by the test CA but absent from its test allowlist; the
   negative tests checked the distinct server error codes. This does not
   implement first-time pairing: the server's test CA and approved fingerprint
   are provisioned before the handshake. The test does not authorize actions,
   test USB CDC or entropy on hardware, or establish a production certificate
   policy. Its CA and generated credentials are disposable test data.

   TLS alone does not solve initial mutual trust: unknown identities still need
   a session-bound user comparison. The exporter experiment is not a production
   protocol selection or a security review. Certificate lifecycle, mutual
   authentication, session resumption, timeout, replay/downgrade policy and
   device entropy lifecycle still require design, tests and independent
   review. Do not disable certificate verification in production or treat an
   unverified TLS connection as paired.

   The current `waveshare_5b` configuration has
   `CONFIG_MBEDTLS_HAVE_TIME_DATE` disabled. In the pinned mbedTLS source,
   X.509 validity-date checks are conditional on that setting; certificate
   expiry must not be assumed to be enforced. In QEMU, the disabled setting
   accepted an otherwise trusted and pinned client certificate that expired in
   2001. With date validation enabled and a test clock set to 2026, the same
   expired certificate was rejected while a valid one succeeded. The fixed
   QEMU clock is not a trusted hardware clock. A production certificate policy
   must explicitly decide how to handle validity periods and trustworthy time,
   including operation without network time, before such checks are relied on.
   The build also compiles in TLS renegotiation and session-ticket support:
   compilation alone does not establish their runtime use or safe policy.
   [RFC 7627](https://www.rfc-editor.org/rfc/rfc7627) describes TLS 1.2
   session-binding risks; merely having extended-master-secret support
   compiled in is not evidence that it was negotiated or enforced.

  Without a supplied libsodium random implementation, `noise_init_framework`
   aborted in that ESP-IDF/QEMU experiment while attempting to open a system
   random device. A production integration must provide and verify a suitable
   entropy-backed implementation for both libsodium and Noise-C; changing the
   name-table option alone is insufficient.
   Espressif also publishes an independent
   [libsodium component](https://components.espressif.com/components/espressif/libsodium).
   Its [ESP random backend at revision `6e824573`](https://github.com/espressif/idf-extra-components/blob/6e8245736dc39758e738a8ec21d4ea8b94f50d99/libsodium/port/randombytes_esp32.c)
   calls `esp_random` and `esp_fill_random`; it does not by itself ensure that
   a true entropy source is active. The ESPHome Noise-C package explicitly
   depends on a different `esphome/libsodium` component, so substituting
   Espressif's port is not a supported, verified integration. Component
   compatibility, duplicate symbols, RNG lifecycle and interoperability would
   all need testing before considering it.
- Store a distinct host identity for each paired computer, with clear display
  names and fingerprints. Device-side management must allow the user to revoke
  one computer or reset all pairings through physical confirmation. The chosen
  capacity is eight computers; reject new entries when full rather than
  silently replacing an existing computer. The firmware now has a tested
  in-memory list with bounded names, duplicate detection and independent
  removal. An isolated NVS adapter stores the list as a single versioned blob;
  it rejects malformed, oversized, duplicate or unsupported records and does not
  replace the caller's list on read failure. A QEMU test covers missing data,
  malformed records, explicit empty storage, reboot persistence and individual
  removal across a reboot. The adapter is not connected to the running firmware,
  user confirmation or authentication. Its 32-byte fingerprint field does not
  itself verify an identity; the protocol and fingerprint derivation remain
  undecided. The list alone must never authorize actions or be presented as
  completed pairing.
- NVS errors and missing records must be surfaced, not silently treated as an
  empty registry or followed by erasing storage. After a failed write, the
  outcome may be ambiguous: stop authorization and reload/reconcile the record
  before use. A successful read does not prove that a previous value was not
  restored; this unencrypted and unauthenticated storage cannot prevent
  tampering or rollback. The QEMU test does not simulate power interruption,
  establish atomic cross-device pairing, or validate real flash behavior.
- Protect the Windows private credential for the current user, for example
  using [Windows DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata),
  without the machine-wide flag. Do not place private keys in profiles, exports,
  logs or source control. Device-side credentials in the current unencrypted
  flash remain extractable; erasing or replacing them invalidates pairings.
  Handle failed or interrupted persistence explicitly and provide re-pairing.
  [ESP-IDF NVS documentation](https://docs.espressif.com/projects/esp-idf/en/v5.4/esp32s3/api-reference/storage/nvs_flash.html#security-tampering-and-robustness)
  describes recovery after power loss, with a possible loss of the key-value
  pair being written. It does not establish an atomic transaction spanning
  multiple NVS keys or both devices. A future design must handle ambiguous
  writes and partial pairing or revocation explicitly and must not silently
  erase NVS or accept a partially restored registry.
  The current storage primitive protects bounded data using user-scoped DPAPI,
  checks the decoded format and digest, and atomically replaces the encrypted
  file. DPAPI is generally tied to the user's logon and computer, with
  documented exceptions such as roaming profiles. Python cannot guarantee
  zeroization of all plaintext copies in memory. Integration, credential
  lifecycle and recovery remain unimplemented.

The currently pinned ESP-IDF **5.4.0** must not be used as-is for a
`protocomm_security2` implementation: Espressif subsequently
[fixed its AES-GCM IV handling](https://github.com/espressif/esp-idf/commit/f8843158b21cc6bd556dd31c2b16ced93d8b9e47)
in the 5.4 release branch. The current DreamPad USB probe does not use this
security scheme. Evaluate a maintained, patched SDK and its interoperability
separately rather than silently changing the existing firmware.

For any selected protocol, explicitly provision a cryptographically secure
random source. The [ESP32-S3 RNG documentation](https://docs.espressif.com/projects/esp-idf/en/v5.4/esp32s3/api-reference/system/random.html)
states that after application startup, without Wi-Fi/Bluetooth or the internal
entropy source enabled, RNG output is only pseudo-random. The internal entropy
source also conflicts with ADC or RF use; design and verify its lifecycle and
DRBG seeding alongside the board's peripherals before generating identities or
session keys. The current application initializes the board before installing
and enabling its temperature sensor. A possible seed window is before board
initialization, but peripheral usage and temperature operation must be verified
on the actual device; the RNG implementation touches SAR ADC and temperature
sensor-related registers.

An initial hardware seed alone is not a complete mbedTLS CTR-DRBG integration.
The pinned mbedTLS implementation can call its entropy callback again on
automatic reseed (the library default interval is 10,000 requests) or when
prediction resistance is enabled. The callback must never silently use
`esp_fill_random` as true entropy after the source has been disabled. A design
must either obtain verified entropy safely for every reseed or fail closed,
with a reviewed lifetime and recovery policy. Account for the documented
entropy and nonce requirements, concurrency, error propagation, restart and
zeroization. An isolated seed-once CTR-DRBG guard now blocks use before
successful seeding, clears output and permanently invalidates the context on
generation error, and refuses entropy requests after seeding. Its conservative
policy causes automatic reseeding to fail; recovery requires a new instance
and verified fresh entropy. The caller must serialize access and ensure the
seed callback actually supplies sufficient entropy. An isolated mutual-TLS QEMU
variant used the guard's mbedTLS RNG callback successfully during a handshake;
a deliberately invalidated guard caused that handshake to fail. The test uses
deterministic entropy and does not prove that every TLS or other cryptographic
random path uses this callback. The guard is not connected to Noise, USB, the
running firmware, or an entropy provider; it has not been verified on hardware
or reviewed as a production key-generation solution.

An isolated ESP-IDF 5.4.0/QEMU test exercised the bundled mbedTLS CTR-DRBG
using an intentionally deterministic test callback. It observed a reported
error when the callback refused initial seeding, and a reported error on the
request after 10,000 successful one-byte requests when the callback refused the
automatic reseed. With prediction resistance enabled, the next request also
reported an entropy error. In a separate intentional misuse test, calling
`mbedtls_ctr_drbg_random` after a failed seed nevertheless returned success
and produced identical output from two unseeded contexts. The application must
therefore gate every request on successful initialization and discard the
context on any seed error; it cannot assume the library enforces this for it.
These observations apply to the tested build and cases. They do not measure
entropy, establish safe access to hardware peripherals, or prove that a
caller handles errors correctly. The test callback is not suitable for
generating real keys.

In the pinned ESP-IDF source, `mbedtls_hardware_poll` calls `esp_fill_random`
and reports success without checking that a true entropy source is active.
The ESP32-S3 `bootloader_random_enable` implementation configures SAR ADC and
TSENS-related registers, while its header warns against concurrent ADC or RF
use. Consequently neither the default mbedTLS entropy callback nor enabling
the bootloader source alongside the running application is a sufficient
fail-closed entropy lifecycle. This is a source-code observation, not a
hardware characterization or an assessment of random-output quality.

Additional constraints found in the pinned ESP-IDF 5.4.0 sources:

- The application entry point runs in a FreeRTOS task; reaching `app_main`
  before board initialization does not by itself prove exclusive access to
  ADC and RF across tasks and both cores. Wi-Fi being compiled in also does not
  prove that its RF entropy source is active. The newer
  [ESP32-S3 RNG documentation](https://docs.espressif.com/projects/esp-idf/en/latest/esp32s3/api-reference/system/random.html)
  additionally cautions that RF entropy may be unavailable during sleep.
- In the pinned SDK's `esp_system/startup.c`, secondary initialization runs
  concurrently across cores, then `freertos/app_startup.c` starts the
  schedulers and waits for the other core before calling `app_main`.
  The linked IPC constructor creates tasks before this point. Therefore neither
  an `app_main`-only lock nor assuming the other core is idle establishes
  peripheral ownership. A future design must audit every enabled startup hook,
  component, interrupt and RF/ADC user and enforce ownership for their entire
  lifecycle, including across future configuration and dependency changes.
- The pinned `freertos/app_startup.c` contains a weak `port_start_app_hook`
  intended for FreeRTOS port/architecture startup before CPU0 starts its
  scheduler; CPU1 waits for CPU0's scheduler flag. An isolated QEMU test with
  deterministic entropy seeded and used the guard there, checked both
  per-core scheduler flags were clear, and used it again after startup with
  hardware AES enabled. This does not test the physical source, interrupts,
  active DMA, peripherals configured by earlier constructors or initialization
  hooks, reset/sleep paths, or real startup timing. The configured interrupt
  watchdog is already initialized before the hook. This internal hook is not
  adopted for production.
- The pinned SDK implements newlib `_lock_acquire` as a no-op before the
  scheduler starts; hardware AES uses such a lock. ADC driver locks likewise
  use newlib locks, while `bootloader_random_enable` directly configures ADC
  registers without acquiring them. On ESP32-S3 the SDK's `adc2_wifi_acquire`
  does not take the ESP32-specific ADC2 lock. Consequently these locks alone
  do not prove ADC, RF, or crypto-engine exclusivity in an early hook or across
  the rest of startup.
- The pinned ESP32-S3 `esp_random` implementation uses a shared, non-atomic
  `last_ccount` to space hardware RNG reads and explicitly does not enter a
  critical section. Its implementation alone does not establish read spacing
  under simultaneous calls from other cores or interrupts. A production
  entropy window must also audit and coordinate all RNG consumers, not merely
  ADC and RF users; an isolated smoke test cannot establish this invariant.
- In the bundled `ctr_drbg.c`, a failing entropy callback returns directly
  from the reseed routine before its local seed buffer reaches the explicit
  zeroization at the normal exit. If a callback writes data and then fails,
  or a later nonce callback fails, partial seed material may remain on the
  stack. Freeing the DRBG context does not clear that separate stack buffer.
  The isolated guard now sets the entropy length to at least 1.5 times the
  selected AES key size, avoiding a separate nonce callback, and zeroizes the
  output buffer when its source reports an error. This addresses those
  callback-failure paths for the pinned implementation, provided the entropy
  source reports failures correctly. It does not repair the SDK implementation
  itself or establish entropy quality; revalidate if the mbedTLS configuration
  or version changes, and review before using real key material.

Source audit of the configured board and current startup path:

- `sdkconfig.waveshare_5b` selects Waveshare ESP32-S3 Touch LCD 5_B and has
  Wi-Fi support compiled in but Bluetooth disabled. The application source
  contains no Wi-Fi initialization/start or Bluetooth controller start calls;
  compile-time support alone does not mean RF entropy is active.
- The pinned `espressif/esp32_display_panel` 2.0.0 board definition uses an
  RGB LCD, I2C GT911 touch controller, and I2C CH422G expander. Its board
  startup configures those buses, GPIOs, and display/touch devices; this audit
  found no ADC or RF initialization in the selected board definition.
- `main.cpp` constructs and initializes the board before installing and
  enabling the temperature sensor. Thus the start of `app_main`, before board
  construction, is a candidate window for a temporary seed operation.
- An isolated smoke-test app was run on the Waveshare device. It enabled the
  internal source, seeded the DRBG with one 48-byte read, disabled the source,
  generated two different nonzero output blocks, and repeatedly printed
  `HW RNG SMOKE PASS`. Only the factory app image at `0x10000` was replaced;
  the partition table and NVS were left intact. The original DreamPad app was
  restored afterward and its flash write was read-back verified.
- The smoke test confirms that this API sequence completed on the device; it
  does not measure or certify entropy quality, prove exclusive ADC/RF access
  across all ESP-IDF tasks, or validate the product's full startup lifecycle.
  A subsequent run of the extended test also installed, read and cleaned up the
  temperature sensor after the entropy window closed, reporting 37.1 C and
  `HW RNG SMOKE PASS`. The complete original app partition was restored and
  verified against its backup, and the diagnostic USB probe responded.
  This additional check still cannot prove exclusivity or statistical entropy
  quality.
  A separate, test-only `test_early` variant also passed on the board before
  scheduler startup, reporting a 1,748 microsecond seed window and 36.1 C
  afterward. The original app partition was restored and verified, and its
  diagnostic USB probe responded. This single timing observation does not
  establish a worst-case bound or source exclusivity. QEMU-only variants of
  both startup paths also passed with an emulated RNG and temperature checks
  disabled. None of these test apps is production firmware.
  A separate characterization app was built to count 1 MiB of hardware RNG
  output, followed by sequential ADC1 and Wi-Fi checks. After several flash
  attempts ended with USB serial disconnects, one run collected 1,048,576
  bytes, with 4,194,546 one-bits and 4,196,749 runs. The frequency and runs
  p-values were 0.867284 and 0.0913411, respectively (significance 0.01).
  The maximum observed entropy window was 183,788 microseconds; ADC1 channel
  5 then read 4045 and Wi-Fi station mode started and stopped without a
  connection. The app ran under the scheduler, not in the early seed hook.
  This is neither a timing bound nor a raw entropy estimate, certification or
  proof of peripheral exclusivity. The full original app partition and
  unchanged NVS were verified against backups after restoration, and the
  original app answered its USB probe.
  No hardware entropy provider is integrated into the product firmware.
  Revalidate against dependency changes and keep pairing disabled pending
  lifecycle review and independent security review.

### Proposed authenticated sessions and actions

After pairing, authenticate both peers against the saved identities on every
connection, derive fresh session keys and protect every message that can affect
an action decision. Bind protocol version, roles and session context to the
handshake. Enforce authenticated ordering or replay rejection, strict message
limits, timeouts and teardown on authentication failure. Never downgrade an
authenticated session to the legacy protocol after an error.

An action event must be authenticated and bound to the current session, the
acknowledged displayed profile/page revision and an occupied slot; reject stale,
duplicate, reordered or malformed events. The page data and acknowledgement
used to establish that binding must also be authenticated. Reconnect and page
change invalidate old event context. Authentication does not itself authorize
shell commands: a future action executor must be separately enabled by the user
and apply explicit per-action policy. Begin with a single configured keyboard
shortcut; arbitrary scripts, shells and network calls remain disabled.

In a future authenticated mode, unauthenticated fallback would have to remain
display-only and authentication errors must not silently fall back to the
legacy nonce. The current experimental opt-in action mode does not meet that
requirement.

### Required verification before enabling actions

Tests must cover successful pairing and reconnect, both confirmation rejections,
timeouts and interruption at each persistence step, multiple independent
computers, per-computer revocation and full reset. Exercise invalid keys,
modified handshakes and messages, wrong identities, replay, duplicates,
reordering, stale displayed-page identifiers, downgrade attempts and loss of
credentials. Verify that every failure and all legacy sessions execute no
actions. Cross-language test vectors and on-device testing are required, followed
by an independent security review of the chosen protocol and implementation.

## OTA and trust

ESP-IDF OTA needs `ota_0`, `ota_1` and `otadata`; a factory partition is
also requested. According to the [ESP-IDF OTA reference](https://docs.espressif.com/projects/esp-idf/en/v5.3/esp32s3/api-reference/system/ota.html),
the application must validate a newly booted image before marking it valid.
CRC detects accidental corruption, not authenticity. A production design must
use verified signatures, secure boot and an appropriate key provisioning and
recovery process; no production signing keys belong in the repository. Partition
sizes must be justified by the actual firmware image and 16 MB flash.

## Milestones

1. Establish Python 3.12 and ESP-IDF reproducible builds; model and migrate profiles.
2. Verify vendor 5B display/touch and LVGL 9 on hardware; measure memory/latency.
3. Implement secure pairing and a tested protocol, then synchronized profile selection.
4. Add approved HID actions, editors, curated application integrations and plugins.
5. Add verified OTA/rollback, CI hardware testing, release signing and accessibility.

No current coverage figure establishes the requested 80% for the whole product.
