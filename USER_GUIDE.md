# User guide

DreamApp currently manages profile associations locally for the DreamPad device. Use **Layout** to
choose a profile and page, and **Profiles** to edit associations. Select a
profile, edit its name and comma-separated executable basenames, and press Save.
The profile selector does not discard unsaved name or executable edits; save or
restore them before changing profiles. Add and Delete
change the saved list. Import replaces the **entire** list after confirmation;
export writes the current saved list as JSON. Invalid imports leave the existing
file untouched. Profiles are stored in `%LOCALAPPDATA%\DreamPad\profiles.json`.
Back up this file before experimentation.

Clear **Profile enabled** to keep a profile and its settings in the editor while
excluding it from automatic matching, device transfers and the device profile
menu. Its actions cannot run. Check it again to restore it. Availability is
saved immediately; wait for any active page transfer to finish first. If the
displayed profile is disabled, DreamApp switches to an available profile or
sends an empty page when no applicable profile is available.
The device displays one page at a time and may cache icons, so disabling a
profile does not guarantee that previously cached memory or storage is freed.

For an enabled profile, clear **Automatically switch to this profile** to keep
the current device page when that profile's application gains focus. The profile
remains available for manual selection and its actions still require the usual
foreground and opt-in checks. Re-enable the checkbox to resume automatic
switching. This setting saves immediately and cannot change during a page transfer.
The same setting on Home controls its automatic fallback display.

Select a profile and use **More... > Duplicate** to create a copy of its saved pages,
button settings and selected page. The copy has no executable associations:
add different executables manually and save if automatic matching is needed.
Save or restore unsaved profile name and executable edits before duplicating.
Local icon paths are copied as references; image files are not copied.

In **Settings > General settings**, use **Appearance** to select System, Light or Dark. The choice is saved in
`%LOCALAPPDATA%\DreamPad\settings.ini` and restored on restart. System follows
the Windows light or dark color scheme while retaining DreamApp's styling. A
save error is shown and leaves the current appearance unchanged.

Use **Language** in the same panel to select English, Polish or System.
System uses Polish on a Polish system and English otherwise. Changes take effect
immediately, retain unsaved edits and are saved in `settings.ini`. Qt's Polish
translation resources are required for standard dialog buttons.

By default DreamApp opens on the primary monitor. Enable **Settings > General settings >
Start DreamApp in the system tray** to start without a visible window on subsequent launches.
If the tray is unavailable, DreamApp opens its window instead. This preference does not
enable automatic startup with Windows. Expand **Settings > Device** to access device
controls and **Settings > Bottom bar buttons** to edit the footer.

When a system tray is available, **Hide to tray** or closing the window hides it while the
application, profile monitoring and USB connection continue running. Click the
DreamApp tray icon or choose **Show DreamApp** from its context menu to restore
the window. **Quick settings** provides the automatic profile and device action
switches, connection status and connection commands. **Quit DreamApp** exits
and disconnects the device. Unsaved profile edits must be confirmed before exit.
If the tray is unavailable, the hide button is disabled and closing the window
asks whether to exit.
Only one current DreamApp instance may use the local profile directory at a
time. Starting another displays an error; restore the existing window from the
system tray instead. The lock is released on exit and recovered after a crash.
Close older versions before starting this version, because they do not respect
the lock.

For the selected profile, the grid follows the selected device page. The
Home page of the Home profile has a clock, ten editable tiles in two columns and a vertical
volume control on the right; other button pages use a 5 × 4 grid.
On first load, older profiles are backed up next to the profile file and
migrated to 20 positions. Buttons in positions 21–32 move to a new continuation
page immediately after their original page; existing page and button IDs are
preserved. Close older application versions before migration. Normal button
pages require firmware advertising `grid-20-v1`; update the firmware and desktop
together. New firmware also rejects ordinary pages sent by older applications to
prevent buttons from appearing at the wrong positions.
Click a configured tile to edit it, or click a grey empty position to add a
button there. Clicking the grid never executes the configured action. Right-click
a configured tile and choose **Delete button** to remove it after confirmation.
Color (`#RRGGBB`) is validated; description,
PNG path, action type, shortcut or macro text, and script path are stored in the
profile. The Application action also stores a local `.exe` or `.lnk` path, and
Folder stores a selected folder path. Actions without a custom icon use a
built-in icon with the Name drawn on it. Keyboard shortcuts, macros, scripts,
integrations, folders, window layouts, websites and profile navigation have
their own defaults; applications use the DreamPad logo until an application
icon is available. Recognized shortcuts such as `VolumeUp`, `MediaPlayPause`,
`Ctrl+C` and `Ctrl+S` have distinct defaults. Other shortcuts retain the
keyboard icon. The clock remains a live widget. For custom PNGs, a
nonempty Name takes precedence; leave Name empty to show the PNG instead. Use
**Browse...** beside PNG icon to open the bundled icon library, or navigate to
your own PNG. The library includes project and file operations (new/open project,
save, save all, import and export), editing, zoom, settings, preferences, tools,
properties and help, alongside media controls and system icons. Icon selection
changes appearance only; configure the corresponding action separately. Selected bundled
icons keep their Name and are saved as portable DreamPad references; custom PNGs
remain file paths. Selecting an icon overrides automatic choice; clear the icon
field to restore it.
On older firmware without icon transfer support, named actions without custom
icons appear as text and the transfer status reports this limitation.
The Home volume panel uses matching speaker icons; when muted, it displays
`MUTED` and the last icon offers unmute. The updated panel requires updated
firmware.
Button changes save immediately.
In the button dialog, select an action, configure its relevant settings and then
choose its appearance. Navigation uses **Choose target...** to select a profile
and page. **Choose...** opens a color picker; the tile preview updates
as you edit the name, color and PNG path. Invalid colors and unavailable icons
are reported below the preview. The preview is approximate. Switching the action type enables the
relevant fields without discarding the other action settings.
Changes to the profile name and executable list require Save. PNG files are not
copied into exports, and action contents are not sent to the device.
Versions 1 to 17 load as version 18; older profiles are enabled and automatically
switched by default. A legacy Default profile is renamed Home and migrated
automatically: the first ten non-clock/non-volume actions become Home tiles,
and any remaining actions, including old clock and volume buttons, are kept
on later pages. Other pages and actions remain intact. Migration is backed up
and saved atomically. An existing legacy
profile named Home is renamed Home (copy), or given a numbered suffix if needed.
Older versions of DreamApp (formerly named DreamPad) cannot read version 18.
Existing shortcut text remains
unchanged and is assigned the Shortcut action, even if it contains commas.
Back up profiles before
upgrading, and close older application instances before using the new version to
avoid overwriting changes with an old format.

Use the page selector to choose the page being edited. The grid shows that
page's occupied and empty slots. Use **Page options...** for Add page, Rename page and
Delete page. The computer health page and the Home page
cannot be deleted. Deleting another page
requires confirmation and also deletes its buttons; at least one page must remain.
The page selector chooses the page for new buttons. Buttons fill empty slots on
the selected page first; if needed, further pages are used or created.

Drag a configured tile onto another position on the same page; an occupied
position swaps the buttons. To move to another page, right-click the tile and
select the destination from **Move to page**, or select the button and use the
**Move to page** control and its page dropdown. DreamApp places it in the first
free position and leaves the source empty. A full destination or the computer
health page is rejected without changing either page; Home has ten positions.
To keep the original and make a duplicate instead, right-click the tile and
choose a destination under **Copy to page**, or select it and use **Copy to
page** below the grid. The copy keeps the button configuration and is added to
the first free position on another page of the same profile; the original is
left unchanged. Buttons cannot be copied to another profile.
Page and button changes save immediately, while unsaved profile name
and executable edits remain unsaved.

Use Add template to append labels for FreeCAD, KiCad, Visual Studio, Outlook or
Teams to the selected profile. Existing buttons are kept, and names already
present are skipped case-insensitively. These are labels only: they do not
configure or execute commands or keyboard shortcuts.

FreeCAD is distributed as a profile extension and will be installed from the
Marketplace like other extensions. It includes pages for Part Design, Part,
Sketcher, Draft, Spreadsheet and Assembly. Select the corresponding workbench
in FreeCAD yourself: changing pages does not switch workbenches.

Select Preview to see the selected page and saved PNG icons;
Previous and Next navigate pages, including empty ones. This is an approximate desktop preview,
not the firmware display, and buttons do not execute actions. Relative icon paths
are resolved from the directory containing the local `profiles.json`. Icon files
are not included in exports, and network paths and URLs are not supported. PNGs
larger than 16 MiB or 4096 pixels in either dimension are rejected in the preview.
If an icon cannot be loaded, the preview shows a warning; hover over the tile for
details. Save profile name edits before previewing.

The foreground status reports the matched executable and profile. **Automatically
show the matched profile's selected page** is enabled by default; when enabled,
the app sends that profile's last selected page when the active application
changes or after connecting to firmware that advertises `page-v1`. Choose the
desired page in the editor before switching to its application. Page selection
is saved per profile and defaults to page 1 for older profiles.
With automatic display enabled, the editor also selects the matched profile.
It waits while a dialog is open or the edited profile
has unsaved name or executable changes; save or revert those fields to allow
the editor to follow the active application. When Windows Explorer has focus
(including the desktop), the editor also follows Home if no profile matches.
Other unmatched applications leave the editor selection unchanged.
When the number of pages changes, automatic synchronization also updates the
displayed page's navigation limits.
After a USB disconnect, device restart, or power loss, reconnecting does not
require importing profiles again: the desktop app resends the matched profile's
selected page when the device advertises `page-v1`.
When no application matches (including when there is no active window), the
device uses the last selected page of the profile named **Home**.
Matching the name is case-insensitive.
Exactly one enabled profile must have that name; otherwise the foreground status reports
that the fallback is unavailable and no fallback page is sent. A Windows error
reading the foreground process is reported rather than treated as a match.
Turn off the checkbox to have the editor send its selected profile and page
automatically. On firmware with `profile-menu-v1`, touch the profile name in the
header to choose a profile on the device in either mode. In automatic mode this
manual choice stays visible until the foreground application changes to a
different profile. The updated
device menu shows up to eight profiles in four rows of two tiles; use Previous
and Next for additional profiles. Use **Move up** and **Move down** to reorder
profiles. Reorder any profile's pages by dragging them in the **Page** dropdown,
or use **Page up** and **Page down**. This includes Home and Computer health.
The selected page stays selected after reordering. Reordering those special
pages requires firmware with `profile-menu-v1`; older firmware rejects transfers
of those pages at their new positions. Manually displaying a profile does not
bypass the active-application check for its actions.
With compatible firmware advertising `home-nav-v1`, the DreamPad button on the
bottom bar opens the Home profile's Home page by default, even if it has been
reordered. Expand **Settings > General settings** and use **Home button target** to choose any profile and page
instead; missing or disabled targets are reported, not silently replaced.
The two configurable buttons beside DreamPad/Home are edited in
**Settings > Bottom bar buttons**. The bottom-bar preview is on the left and the
searchable, categorized list of available actions is on the right; drag the divider
to adjust their widths. Drag an action from the list onto either `+` slot in the
preview; the regular button editor then configures its name, icon and action.
Drag the two configured buttons to swap their positions, click one to edit it,
or right-click it to clear it. A navigation action displays only the selected
page name and can target any saved profile and page. Previous, DreamPad/Home and
Next remain fixed. Navigation actions do not require enabling device actions;
other actions follow the active-profile and device-action safeguards used by
regular buttons, except the installed Screen Color Picker and Text Clipboard.
They use the cursor or active application regardless of the foreground profile.
Device actions must still be enabled. The footer requires firmware advertising `footer-nav-v1`;
older firmware keeps the two configurable buttons disabled.
Under **Settings > General settings > Device page button**, choose the page name and number, only the
name, or only the number. The default is the name with a smaller number.
Long names are shortened to fit. This setting requires firmware advertising
`page-display-v1` and is synchronized when the application connects. Page names
support Latin and Latin Extended-A characters, including Polish letters.
Under **Settings > General settings > Header clock size**, select 50%, 75% or
100% (the default). DreamApp remembers the selection and sends it when a
compatible device connects. The setting requires `header-clock-size-v1`;
older firmware leaves it unavailable. The clock on the Home page is unchanged.
With firmware advertising `page-menu-v1`, tap the page button on the device to
choose a page directly; use Previous and Next in the menu for further pages.
Pending profile edits are preserved. In automatic mode the selected target
stays visible until the foreground application changes to a different profile;
switch away from and back to the application to restore its profile. You can
also click a profile in DreamApp or use **Send page to device**. Its actions
still require the matching foreground application, except the installed Screen
Color Picker and Text Clipboard. The default Home profile must
be enabled and uniquely named; unavailable targets and transfer errors are reported.
Labels, colors and supported
icons are transferred; shortcuts and actions are not. The saved page is restored after restarting the
desktop app. Windows permissions may prevent querying some processes; the error
is displayed.

## Extensions (preview)

Open **Extensions** to browse the Marketplace on the left and see installed
extensions on the right. Drag the divider to adjust their widths. Select a
plugin to expand its details and available actions.
Set an HTTPS `catalog.json` address in **Settings > General settings**, then select **Load
marketplace**. The address is saved after a successful load, indicated by a
green check on the button. Search by name, author or description,
select an entry and install it, or use **Install extension package...** for a
trusted local ZIP. FreeCAD is installed as a Marketplace profile extension, not
as a built-in one-click preset. HTTP is allowed only for local testing; no
public marketplace is configured by default.

Profile extensions create a new profile and may ask to transfer automatic
application detection from an existing profile. Save unsaved profile edits
first. On uninstall, choose whether to remove or keep the created profile.
Files are retained because other profiles may refer to them; executable
associations are not automatically restored. Additional FreeCAD commands
without verified shortcuts are left unassigned; configure those shortcuts in
FreeCAD and DreamPad before using them.

Newly installed extension PNGs are stored under the application's
`_internal\dreampad\assets\<extension>` directory, in an individual installation
subdirectory. Existing extensions keep their original icon paths until updated
or reinstalled. Installation requires write access to the application directory.

Action extensions add entries to **Actions** on the right of the profile
editor. Each entry displays its action symbol; installed actions can provide
their own packaged PNG. Search the list, drag a built-in or installed action to
a button position, and configure it. Replacing an existing button requires confirmation;
cancelling leaves it unchanged. The Home page has ten button positions and the
health page does not accept buttons. Removing an action extension removes its
entries from the list but keeps existing buttons and their files. Installing a
newer version updates references to its packaged files.

Install only trusted extensions: integration scripts run with your Windows
account's permissions when their actions are invoked. They are not sandboxed.
Python scripts require a separate Python installation. The experimental
marketplace supports free profile and action extensions when the server has
been updated for both kinds; paid plugins and automatic updates are not available.

### Text Clipboard

Add **Text / Text Clipboard** to one or more buttons. Each button has its own
text slot. Select text in the active application and briefly press an empty
slot to copy it; press again to paste it. Hold the button to clear that slot.
The `+` badge means empty, `OK` means filled, and `!` means an error. Copy and
paste use the Windows clipboard and leave the last used text there. Applications
must support Ctrl+C and Ctrl+V, and device actions must be enabled.

On first use the plugin creates
`%LOCALAPPDATA%\DreamPad\TextClipboard\config.json`. Set `"storage"` to
`"session"` to keep all slots only until DreamApp exits, or `"persistent"` to
save them across restarts. Session mode does not clear Windows clipboard
history or cloud synchronization. Session mode requires an updated DreamApp; older
versions report an error. Persistent text is stored unencrypted in
`integration_states.json`; do not store secrets in persistent slots. Clear
each persistent slot **before** switching to session mode: changing the file
does not erase existing stored text. The new mode takes effect when a button is
next pressed and starts that button empty. The slot limit is 60,000 bytes of
JSON-encoded state. Only text is supported.

## Device display

When no desktop session is active, the device shows the DreamPad logo and
“Your workspace, at a touch”. It returns to this screen after the USB connection
is lost or after 15 seconds without host activity. The screen needs power to
remain visible. On connection the app sends the selected profile page.
The disconnected screen and revised styling require the new firmware and
have not yet been verified on hardware.
When connected, the device follows the application's light or dark theme,
including the resolved System setting. The disconnected logo retains its dark
brand background.

The Home profile's Home page has a large clock and date, volume controls and
ten editable tiles, initially including This device, Documents and Downloads.
Choose an Application action and a local `.exe` or `.lnk` to launch a program from a tile.
The clock and date follow the computer while connected and do not require actions.
The controls adjust the current default Windows audio output in 5% steps; MUTE
and UNMUTE change its mute state without changing the level. Setting a level
above zero also unmutes it. The controls and tiles require **Enable device actions**.
The controls are disabled when volume is unavailable or actions are disabled.
MUTE also requires a desktop application that supports it; it stays disabled
with older applications. The Home layout
requires firmware advertising `home-v1`; other profile pages retain the grid.
Install the project's Windows dependencies after updating the desktop application.
Weather is not implemented.

On compatible firmware, adjust **Screen brightness (software)** in the device
panel and select **Apply brightness**, or use the **−** and **+** buttons on the device's Home
screen. The range is 20–100%. This dims the image, not the physical backlight,
and does not reduce its power consumption. Each device button press changes
brightness by 10 percentage points, within that range. The device saves the
value across restarts.

The Home profile's **Computer health** page displays DreamPad measurements on
the left and computer measurements on the right, with fixed-size areas when
individual measurements are disabled. The computer area displays CPU and RAM usage, NVIDIA
GPU memory, network receive/transmit rates and each local mounted disk's used
and total capacity as numeric values. RAM, GPU memory and disk capacities use
decimal GB (1 GB = 1,000,000,000 bytes), rounded to two decimal places; network
rates remain in KiB/s.
Scroll the disk area to see additional mounts. Select the page in the editor to
enable or disable each group of measurements; these settings are saved locally.
The preview shows the layout without collecting measurements.
The separate **Device health** options show approximate two-core ESP CPU load,
used/total internal and PSRAM heap, and used/total SD capacity. Each can be
disabled independently. SD shows unavailable if it cannot be read. The new
device measurements require firmware advertising `device-health-v1`; they
have not yet been verified on hardware.

Measurements run only while the device has acknowledged and is displaying this
page; they stop during page changes or disconnection. The last selected page is
restored when the Home profile becomes active, so select Home before leaving
if you do not want the health page restored automatically. This feature requires
Windows, the `psutil` dependency and firmware advertising `health-v1`. NVIDIA
GPU memory additionally requires `nvidia-smi`; other GPU vendors are not
supported. Unavailable values are shown as such rather than as zero. The disk
display supports up to 64 mount points, each with a UTF-8 path up to 128 bytes;
errors are reported in the application. The screen and live samples were checked
on a 5B; longer-term reliability remains unverified. The USB connection is unauthenticated; share these
computer metrics only with a trusted connected device.

On compatible connected USB firmware, **Enable adaptive page cache** is enabled
by default and can be turned off in Appearance. DreamApp chooses up to 12 page
descriptions for RAM caching: the current page, Home, footer destinations and the
page to the right of Home take priority, and remaining places use page/profile
frequency, recency and the active profile. It prefetches selected pages while
idle; an interaction takes priority. The cache is lost on restart.

The 12 entries hold page descriptions, not 12 complete sets of icons. Icons
have a separate, limited RAM cache and may also be reused from an optional SD
card. Missing or changed content requires a transfer, so a cached description
does not guarantee an instant page switch. No speed or screen-stability
improvement has yet been confirmed on the device.

Usage counters and last-use times are stored locally in
`%LOCALAPPDATA%\DreamPad\local-usage.sqlite`. Normal firmware counts a page
after it acknowledges the transfer, not after measuring visible pixels;
prefetches and repeated acknowledgements of the same page are not counted as
new visits, including after reconnect. The database is not a full event history.
DreamApp does not use local snapshots or offline navigation. Existing `dp_pages`
partition data is not cleared or migrated by this change; navigation still
requires the connected app. Changing the partition layout or initializing that
partition requires a verified backup and recovery plan.

The experimental USB check requires firmware built from the current source.
In the desktop app open **Connections** from the left menu and select
**Connect USB**, choose a detected serial port or
enter it manually (for example `COM3`), then select **Connect** and wait for
the probe response. Use **Refresh** if a newly connected port is not listed;
refreshing does not open a port. A detected port is not necessarily a DreamPad,
and discovery does not authenticate it. After a successful manual connection,
DreamApp remembers the USB vendor, product and serial identifiers. While
DreamApp is running it reconnects to that device automatically, including after
a change of COM port or an application restart. The first connection must be
selected manually; ports without these identifiers cannot be remembered. If
multiple ports match, select one manually instead of connecting automatically.
**Connections > Disconnect USB** releases the port and pauses automatic reconnection until
the next manual connection or application restart. USB identifiers are not
authentication and can be copied by another device.
A timeout or serial error is shown in the status line. New firmware also
reports uptime and free/total 8-bit-capable internal RAM and PSRAM; older USB
probe firmware connects but reports telemetry as unavailable. Telemetry was
tested on a 5B, including reconnection. The earlier demo firmware
does not answer the probe. This check and the display transfer are not
authenticated. Close any serial monitor before connecting: only one application
can own the port.
For firmware timing tests, the test build captures timing markers while
DreamApp owns the USB port. After the page switches, select
**Connections > Save firmware timing log...**; do not start a separate serial
monitor during the capture.
When local navigation is armed, the same export also contains a
`HOST_ROUTE_ARM` record. Its times are in microseconds on the DreamApp
monotonic clock: `wait_us` is from the observed page event to preparation,
`prepare_us` covers route preparation, `pin_us` covers the pin transaction,
`arm_us` covers the arm request and response, and `total_us` covers the
entire interval. `origin=page_sent` starts at DreamApp's page confirmation;
`origin=local_event` starts when DreamApp receives a local-page event, not
when the display is ready. `-1` means the start was not observed. These
records describe successful arming only and must not be subtracted from
firmware timestamps.

Firmware advertising the `page-v1` capability enables **Send page to device**.
It sends the selected page's labels, colors and, on firmware advertising
`icon-raw-v1` and `icon-fit-v1`, icon-only PNGs to the device's 5 × 4
display grid. A successful acknowledgement updates the display. With current
firmware and desktop app connected over USB, Previous/Next and horizontal swipes
request adjacent pages of that profile. The computer saves the selected page and
sends it to the device; pages are not cached for offline navigation. If a
request or transfer fails, check the desktop status and retry. Restarting the
device returns to the disconnected screen until another profile page is sent.
Images are fitted to the available tile area without changing their aspect ratio:
204 × 74 pixels on Home and 98 × 80 pixels on the regular grid. Empty positions
are hidden.
With firmware advertising `icon-background-v1`, icon tiles have no visible
button background or border, but their full touch area remains active. The
desktop blends transparent pixels with the current device theme and resends
the displayed icon page when the theme changes. For older firmware, transparent
pixels are blended with the tile color and the previous colored button appearance
is retained.
Firmware without icon support rejects icon-only pages in the desktop app; update
the firmware before sending such pages. Compatible newer firmware receives icons
in larger blocks and caches recently used images in temporary device memory.
The first transfer of an image still sends its pixels; later transfers can reuse
the cached image until it is evicted or the device restarts. An optional
FAT32-formatted microSD card can also retain cached icon pixels across restarts.
exFAT is not supported. The firmware does not format
the card. It creates a `DPCACHE` directory, limited to 4096 files; corrupted or
colliding files are ignored. To clear the cache, power off the device and delete
that directory on a computer. Without a usable card, icons are transferred as
before. Initial writes and reads can slow transfers while the card is accessed
and performance depends on the card. Pages and actions are not stored there, and navigation still requires
the desktop connection. Firmware without
`icon-fit-v1` must be updated before sending icon-only buttons. Button shortcuts and action definitions are not sent to or stored on the
device. A timeout or transfer error is
shown in the profile page display status. The transfer was tested on a 5B.
The faster transfer and cache have been used on a 5B.
Device-initiated profile navigation was tested on a 5B and requires compatible
firmware and desktop app versions.
The connection is unauthenticated, so do not connect to an untrusted USB peer.
The device section displays a USB authentication warning beside the action
setting. Enabling actions still requires trusting the connected USB device.
DreamPad communicates with DreamApp over USB. Bluetooth support has been
removed; existing Windows pairings and device NVS data are not erased.

With firmware advertising `tile-press-v1`, tapping a filled profile tile reports
the press to the desktop's **Device button** status. Empty tiles are ignored;
recognized swipes do not report presses. Reporting was tested on a 5B and
requires compatible firmware and desktop app versions. Action execution has
been tested on a 5B; the new folder and volume controls have not yet been
verified on hardware.

## Optional unauthenticated actions

Actions are disabled by default. After connecting compatible firmware, select
**Enable device actions**. DreamApp saves this selection in
`%LOCALAPPDATA%\DreamPad\settings.ini` and restores it on restart. Actions are
unavailable while disconnected or without the required device capabilities, but
resume automatically when a compatible device connects if the saved selection
is enabled. Importing profiles disables the selection. A script already started
is not terminated.

A connected device or local program able to access the serial stream can forge
presses, and scripts and applications run with your Windows permissions. Do not enable this mode
with untrusted peers or profiles.

The action selector is searchable and groups actions by category. Choose
**Shortcut**, **Macro**, **Script**, **Integration script**, **Application**,
**Clock**, **Folder**, **Window layout**, **Open website**, or **Open profile page** for each button.
Folder allows any existing absolute folder path.
Existing Windows folder buttons remain editable and functional for compatibility;
new buttons should use Folder. Selecting Folder automatically applies a large
purple folder icon with the **Name** drawn on it. Long names are shortened to
fit. Existing folder names previously moved to descriptions are recovered on
upgrade; descriptions, custom icons and colors are preserved. You can select
your own PNG instead; normal name-versus-icon behavior applies to custom icons.
The built-in icon is included with DreamApp and works in exported profiles
without copying an image file.
The clock is a non-action widget synchronized from the computer. For Application,
select a local `.exe` or `.lnk` with **Browse...**. DreamApp extracts the
executable's embedded icon without the Windows shortcut arrow for preview and saves a PNG in the profile directory's `icons` folder on
confirmation. To show the icon, the button name is moved to its description;
you can choose another PNG afterwards. Exports contain paths, not icon files.
If extraction fails, DreamApp reports the error and uses its own logo; the
button can still be saved. A shortcut must resolve to a local `.exe` for icon
extraction. Existing explicitly selected icons are not replaced automatically.
An Application action first activates an existing visible window for the same
executable, including a minimized window. If Windows refuses activation, the
error is reported rather than launching a duplicate. Matching uses the full
executable path; hidden tray-only windows and shortcuts without an executable
target cannot be matched. When a matching window is activated, shortcut
arguments are not run again. If no matching window is found, an `.exe` starts
without a shell in its own directory. A `.lnk` is opened by
Windows and can specify its own target, arguments and working directory: select
only trusted shortcuts. Missing files and launch failures appear in the device
button status. Network UNC application paths are not supported. Under **Keyboard /
Shortcut**, select a searchable **Keyboard action** or type your own shortcut.
Shortcuts support one key A–Z, 0–9, F1–F24, Backspace, Tab, Enter, Esc, Space, PageUp, PageDown,
End, Home, Left, Up, Right, Down, Insert or Delete, preceded by optional Ctrl,
Alt, Shift and Win modifiers, for example `Ctrl+Shift+S`. `VolumeUp`,
`VolumeDown`, `VolumeMute`, `MediaNext`, `MediaPrevious`, `MediaStop` and
`MediaPlayPause` are also supported. `MediaPlayPause` toggles playback; the
separate Play and Pause artwork in the library does not change that behavior.
The selector also includes browser, launch, editing, lock keys and keypad keys.
Keyboard-specific Fn functions without a Windows equivalent are not supported;
browser and launch keys depend on Windows and the active application.
Brightness up/down adjusts supported WMI displays by about 10 percentage points;
many external monitors require their own controls. Microphone actions control the
default Windows capture endpoint, not an application's separate mute or a
hardware mute switch. Errors appear in the device button status.
Brightness and microphone actions are standalone and cannot be used in macros.
A macro is a sequence
of up to 16 such shortcuts separated by commas, for example `V, F`; there are
no configurable delays. Windows keyboard layout, application privileges and
focus can affect results. Unsupported input is reported rather than executed.

### Website buttons

Select **Internet / Open website** and enter an HTTP or HTTPS address. DreamApp
downloads an icon when you finish editing the address, previews it, and saves it
as a PNG when you confirm. This contacts the site before the button is pressed.
For safety, automatic icon requests and redirects stay on the same host and
explicit port and do not downgrade HTTPS. Sites using another host for their
icon may require a manually selected PNG. Download errors are shown; the URL can
still be saved and opened with the built-in website icon. The button opens the address in the
default browser. Icon files are not included in profile exports.

### Profile page buttons

Select **Navigation / Open profile page**, then choose the target profile and
page. The target remains the same if the page is renamed or reordered. A
deleted page or a deleted or disabled profile is reported in the device button
status and is not opened. Navigation works without enabling device actions.
With automatic switching enabled, the chosen profile stays visible until the
foreground application maps to another profile; subsequent page swipes and
navigation buttons still work. Other actions retain their normal foreground
profile and enablement checks. In manual mode, save unfinished profile edits
before navigating to a different profile.

### Window layouts

Choose **System / Window layout**. With device actions enabled, the first short
press saves visible, non-minimized top-level windows; the next short press
restores their positions. The built-in icon shows `+` when empty, `OK` when
saved, `...` while working, and `!` on an error or partial result. To delete a
saved layout, hold the button for one second, then press the same button again
within ten seconds when `?` appears. Hold again or wait to cancel. Alternatively,
right-click the button in the editor and select **Clear saved window layout**.

Window layout and integration actions require firmware advertising both
`tile-state-v1` and `tile-long-v1`; on older firmware they are blocked and
the application reports that an update is needed. State is synchronized again
after a page transfer or reconnection. These new device features have not yet
been verified on hardware.

Layouts are stored per profile and button in `window_layouts.json` next to the
profile file, not in profile exports. The file contains application paths,
window titles and screen positions, which may be sensitive. The action does not
launch missing programs. Windows are matched by executable path, class and
exact title first. If a title changed, a remaining window can be matched by
executable and class only when exactly one saved and one current candidate
remain; this can select a different document in the same application.
Missing, ambiguous, inaccessible or off-screen windows are reported.
Minimized windows are skipped when saving but
can be restored later. Changed monitor arrangements and Windows privilege
boundaries may prevent restoration.

### Integration scripts

**Automation / Integration script** is an explicit opt-in way to use
stateful scripts. A short or long press sends a JSON request over standard input;
the script returns its new state, badge and optional message on standard output.
By default, state is stored per button in `integration_states.json` next to the
profile, not in exports. Scripts may request session-only state in supported
DreamApp versions. See [Plugin development](PLUGIN_DEVELOPMENT_GUIDE.md) for the
protocol and example. Scripts run with the user's Windows permissions and are
not sandboxed. Install and run only code you trust.

For scripts select a `.py`, `.ps1`, `.cmd`, `.bat` or `.ahk` file. No command
line arguments are supported. When running from source, Python uses the
interpreter running DreamApp. The standalone app instead requires an external
Python interpreter: it uses the Windows Python launcher with Python 3.12 if
available, or `python.exe` on PATH. Install any script dependencies separately.
PowerShell uses the system interpreter and its existing execution policy;
AutoHotkey must be on PATH. CMD script paths cannot contain shell
metacharacters. Relative paths resolve from the profile file's directory; UNC
paths are rejected. Script files are not included in profile exports. The script
runs with its directory as the working directory. Only one script can be
started at a time; the status reports launch errors and exit codes.

An action runs only if its acknowledged page still matches the saved button
configuration and its profile matches the current foreground application.
The uniquely named Home profile matches any otherwise-unmatched foreground
application, so its actions can run in many applications. Focus may change
after it is checked. These checks do **not** authenticate the device or prevent
replay, and must not be treated as a security boundary.

The device info line additionally shows the firmware development version and
ESP32-S3 internal chip temperature. The temperature is not ambient temperature
and is intended for diagnostics, not thermal safety decisions. It is shown as
unavailable if the sensor cannot be initialized or read within its configured
-10 to 80 °C range. Older firmware does not send this information. The version
and sensor readings were checked on a 5B, including reconnection; accuracy was
not independently calibrated.
