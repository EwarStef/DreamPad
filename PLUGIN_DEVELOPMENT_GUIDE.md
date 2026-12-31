# Extensions and integration scripts

## Extension packages (experimental)

Profile extensions create one DreamApp profile. Action extensions add reusable
actions to the editor's list and can be dragged onto buttons in any profile.
Action extensions use the existing integration-script protocol, not a general
extension host or custom configuration forms. Paid packages, automatic updates
and publisher accounts are not implemented. The marketplace accepts submissions
for manual review.

## Profile extension packages

Create a ZIP containing `manifest.json`, `profile.json`, and any files used by
the profile under `assets/`. ZIP entry names use `/` separators. Do not include
absolute paths or nested asset directories.
Optional attribution files are `NOTICE.txt`, `sources.txt`, the supported
license text files and files under `licenses/` or `source/`. Each of these
directories contains only files, not subdirectories. Include all license and
attribution material required by the assets you distribute.

Example `manifest.json`:

```json
{
  "schema_version": 1,
  "kind": "profile",
  "price": "free",
  "id": "example.counter",
  "version": "1.0.0",
  "name": "Counter",
  "author": "Example author",
  "description": "A simple counter action.",
  "license": "MIT"
}
```

IDs use lowercase letters and digits separated by dots or hyphens; versions use
three numeric components. `profile.json` uses the existing version 18 profile
format and must contain exactly one profile. For example:

```json
{
  "schema_version": 18,
  "profiles": [{
    "id": "counter-profile",
    "name": "Counter",
    "executables": [],
    "selected_page_index": 0,
    "enabled": true,
    "auto_switch": true,
    "buttons": [{
      "id": "counter",
      "name": "Counter",
      "description": "Increment the counter",
      "color": "#0078D4",
      "icon": "",
      "shortcut": "",
      "action_type": "integration",
      "script_path": "assets/counter.py",
      "application_path": "",
      "folder_path": "",
      "url": "",
      "target_profile_id": "",
      "target_page_id": ""
    }],
    "pages": [{
      "id": "main",
      "name": "Main",
      "kind": "buttons",
      "slots": ["counter", null, null, null, null, null, null, null, null, null,
                null, null, null, null, null, null, null, null, null, null]
    }]
  }]
}
```

Custom icons must be PNG files inside `assets/`; integration script paths must
refer to a packaged `.py`, `.ps1`, `.cmd`, `.bat` or `.ahk` file. Supported
actions are `shortcut`, `macro`, `integration`, `clock`, `system` and
`website`. Home/health pages, navigation targets and application/folder paths
are not supported in these packages. Limits: 16 MiB per archive, 24 MiB
uncompressed, 2 MiB per file and 512 files. Package installation does not
execute scripts. A script runs only when its assigned action is invoked, with
the Windows user's permissions; this is **not a sandbox**. Python integrations
still need a separately installed Python interpreter.

The FreeCAD example can be exported for review with:

```powershell
python marketplace\build_freecad_package.py C:\path\freecad.zip
```

The FreeCAD command refuses to overwrite a file and includes the FreeCAD artwork
sources and license notices. Buttons marked `suggested` use proposed
custom shortcuts; these are not installed into FreeCAD automatically. Assign
them to the matching commands in FreeCAD's keyboard customization before use,
and check for conflicts with the user's existing shortcuts. Review the artwork
terms before distributing the package. Existing profiles are not deleted when
installing an extension.
If an executable is already assigned, the user must approve transferring its
automatic detection. On removal the user chooses whether to keep the created
profile. Extension files are retained to avoid breaking other profiles, and
previous executable assignments are not restored automatically.

The FreeCAD profile also includes a shortcut-sync button. Press it while
FreeCAD is active to queue the latest DreamApp profile shortcuts. The updater
waits until all FreeCAD processes close, backs up `user.cfg`, preserves
existing custom assignments and skips conflicts, then writes the proposed
shortcuts. Restart FreeCAD after closing it for the changes to take effect.
The installed integration script runs with the Windows user's permissions;
installing the profile does not execute it.

Installing a newer version of an installed extension offers an update instead.
It preserves existing profiles, pages, buttons and executable associations,
and replaces references to packaged files with the new version's files,
including references in copied buttons. An update is refused if a referenced
file is missing from the new package. It does not merge new profile-template
buttons or pages into customized profiles. Older files are retained.

## Action extension packages

Use the same manifest with `"kind": "action"`, replace `profile.json` with
`actions.json`, and include the scripts in `assets/`. For example:

```json
{
  "schema_version": 1,
  "actions": [{
    "id": "counter",
    "name": "Counter",
    "category": "Examples",
    "description": "Count presses; long press resets.",
    "script_path": "assets/counter.py"
  }]
}
```

An action package must contain 1–100 actions with distinct IDs. `description`
and `icon` are optional; custom icons must be PNG files inside `assets/`.
Each script must be a supported integration script included in `assets/`.
The archive limits and security rules above also apply. Users can configure
the resulting integration button in the normal editor. Installing the package
does not execute scripts; running them is not sandboxed. Updating preserves
buttons and updates file references; removing the extension removes its
actions from the list but retains existing buttons and files.

Build the example for review with:

```powershell
python marketplace\build_counter_action_package.py C:\path\counter.zip
```

The Counter action shows its value on a generated PNG after a press; a long
press resets it to zero. Each button keeps its own count and icon. Version 1.0.1
preserves counts saved by version 1.0.0 when the package is updated. Generated
icons are stored under `%LOCALAPPDATA%\DreamPad\Counter`; displaying the value
requires DreamApp and a device connection. The first icon appears after the
first press or reset.

The Screen Color Picker samples the screen pixel under the cursor when its
device button is pressed, without requiring a mouse click, and displays a
generated PNG with the sampled color and a large hexadecimal value in
Montserrat Bold, matching the device button font family. The bundled font is
licensed under the SIL Open Font License 1.1. The
text is black or white according to the background's luminance. Sampling occurs
when the integration script starts, after the device event reaches DreamApp;
keep the cursor still briefly to account for this delay.
The screen pixel is sampled in per-monitor DPI-aware coordinates, including
on monitors with different Windows scaling settings.
With a DreamApp version supporting this exception, the installed Screen Color
Picker can run from the displayed profile even if another application is active;
device actions must still be enabled.
Generated icons are stored by color under `%LOCALAPPDATA%\DreamPad\ColorPicker`.
Existing text-only results change to the new appearance after the next
successful sample. Build the local package for review with:

```powershell
python marketplace\build_color_picker_package.py C:\path\color-picker.zip
```

The Text Clipboard action provides a separate text slot for each button. Select
text in the active application and press an empty slot to copy it. Further
presses paste that slot; hold the button to clear it. A `+` badge means empty,
`OK` means a text is stored, and `!` indicates an error. The Windows clipboard
is used and retains the most recently copied or pasted text. This action works
with the active application even when the displayed profile belongs to another
application; device actions must be enabled.

The global configuration is created at
`%LOCALAPPDATA%\DreamPad\TextClipboard\config.json` on first use:

```json
{"schema_version": 1, "storage": "session"}
```

Set `storage` to `session` to keep slots in DreamApp memory until it exits, or
`persistent` to retain them across restarts. Session mode requires an updated
DreamApp; older versions report an error rather than saving session text to
disk. The Windows clipboard and its history or synchronization remain separate
from session storage. Persistent text is stored unencrypted in `integration_states.json` and
is accessible to programs running as the same Windows user. Do not store secrets
in persistent slots. Clear each persistent slot with a long press **before**
switching to session mode: editing the configuration alone does not erase
previously saved text. A mode change takes effect when the button is next
pressed and starts that button with an empty slot. Each slot accepts text whose
JSON-encoded state is at most 60,000 bytes. Images and files are not supported.
Copying requires a text selection and an application that handles Ctrl+C;
pasting requires an application that handles Ctrl+V. The active application
must remain unchanged while the action runs. Build the review package with:

```powershell
python marketplace\build_text_clipboard_package.py C:\path\text-clipboard.zip
```

The action palette displays each built-in action's symbol and uses a packaged
PNG supplied in an action's optional `icon` field when present. Without a custom
icon, it falls back to the built-in integration symbol. Users can also choose a
PNG for an individual button in its button editor.

Existing deployments of the marketplace require an update to accept this new
package kind; updating the desktop alone does not update the server.

The experimental Admin Panel profile can be exported for review with:

```powershell
python marketplace\build_admin_panel_package.py C:\path\admin-panel.zip
```

The ZIP includes `NOTICE.txt` with setup instructions and `licenses/GPL-3.0.txt`.
Before using it, create `%LOCALAPPDATA%\DreamPad\AdminPanel\config.json` for
your own server, for example:

```json
{"host": "admin.example.com", "address": "192.168.1.10", "port": 18763}
```

The button checks the private IPv4 endpoint using normal TLS certificate and
hostname verification, then opens `https://<host>:<port>/admin/` in a separate
Microsoft Edge profile. It maps only that hostname to the configured private
address in that Edge instance; the mapping applies to all ports on that host.
The profile keeps its own browser data and sessions, separate from the normal
Edge profile. The integration does not change Edge's DNS settings, firewall,
or Windows DNS. The user must ensure Secure DNS is enabled in the separate
profile if required. The endpoint must be reachable over the LAN or VPN and
must have a certificate valid for the configured hostname. The private
configuration is not included in the distributable package.

The integration requires Windows, Microsoft Edge, a separate Python 3.12
interpreter in installed builds, and a connected device with integration
support. Select the Admin Panel profile, send its page to the device and keep
DreamApp as the foreground application when pressing the button. The profile
is associated with `dreampad.exe` so the existing active-profile safety check
permits its action; installation may require transferring that association.
An earlier version was exercised with a private NAS and Secure DNS enabled;
this is not a guarantee of other deployments' security. The extension remains
experimental and is not published to the marketplace.

## Integration script protocol

DreamApp supports experimental, explicitly selected integration scripts. This
is not a sandbox. A script runs with the Windows user's permissions; only
select trusted code. Device action execution must be enabled, and the normal
active-profile checks still apply except for the installed Screen Color Picker
and Text Clipboard actions.

Select **Automation / Integration script** and choose a local script using the
same supported types and interpreter rules as the existing Script action. A
fresh process is started for each short or long press. DreamApp sends one
UTF-8 JSON object on standard input and closes it:

```json
{"version": 1, "event": "press", "state": {"count": 2}, "session_storage_supported": true}
```

`event` is `press` or `long_press`; initial `state` is an empty object. On
success, write exactly one UTF-8 JSON object to standard output and exit with
code zero:

```json
{"state": {"count": 3}, "badge": "READY", "message": "Count: 3"}
```

`state` must be a JSON object; `badge` is `EMPTY`, `READY`, or `ERROR`.
`message` is optional and appears in the desktop device-button status (maximum
500 characters). An optional `icon` string points to a local PNG, absolute or
relative to the profile directory; it replaces the displayed icon. An empty
string removes the override, while omitting `icon` keeps the previous one.
The host validates PNG size and dimensions before saving the result. Updating
an icon currently resends the displayed page. Write diagnostics to standard
error. Nonzero exit, invalid
output, startup failure or a 30-second timeout are reported without replacing
the previous saved state. Request and response are limited to 64 KiB, and
standard error is limited to 64 KiB.

By default, DreamApp persists state and badge separately for each profile/button pair in
`integration_states.json` next to the profile file; state is not exported with
profiles. Do not store credentials there. When the request contains
`"session_storage_supported": true`, a script may return
`"state_storage": "session"` to keep its state and badge in memory until
DreamApp exits. The stored on-disk state for that button is cleared. Older
hosts do not provide this flag, so scripts must check it before returning
sensitive session-only state. Omit `state_storage` or use `persistent` for
the default behavior. Any files written by the script itself are not managed
or erased by this option. `BUSY` is displayed automatically
while the process runs. These actions require firmware supporting badges and
long presses; older firmware is rejected. A user can also select a PNG in the
button editor.

An example is [counter.py](examples/integrations/counter.py): tap to increment,
or hold to reset. The script file is not included in exported profile JSON.
