# Touch-to-page navigation diagnostics

The diagnostic firmware is built with PlatformIO and enables
`DREAMPAD_INPUT_LATENCY_DIAGNOSTICS`, `DREAMPAD_TOUCH_DIAGNOSTICS`, and
`DREAMPAD_RENDER_DIAGNOSTICS`. It keeps measurements in RAM while DreamApp
uses the USB serial connection. In the matching diagnostic DreamApp, use
the firmware timing read button and save the captured log. Do not open a
separate serial monitor on the same port.

## IRQ-to-read diagnostics

The dump also contains `TOUCH_LATENCY` and `TOUCH_READ_TRACE` records paired
by their `index`; the trace's `read_end` equals `detected_us`. They cover
touches even when navigation does not complete. `read_start` and `read_end`
bound `readPoints`; `previous_unpressed` is the end of the last unpressed
read. `handler_start` and `previous_handler_end` delimit the current and
previous LVGL handler calls. `notify_wake` is the latest task-notification
return, and `previous_wait_start` / `previous_wait_end` describe the latest
completed display-buffer wait. These are context markers, not proof that a
particular IRQ caused a wakeup or a read.

`TOUCH_IRQ` records give a monotonic sequence and the low 32 bits of the IRQ
timestamp, in microseconds. The clock wraps every 2^32 microseconds; compare
with nearby full-width timestamps using unsigned 32-bit differences. The
`TOUCH_IRQ_BUFFER` line reports retained and overwritten records. An absent
IRQ or an overwritten entry must not be inferred. Sequence snapshots in
`TOUCH_READ_TRACE` refer to the end of the previous unpressed read, the start
and end of the current read, and immediately after consuming the latched IRQ.
The snapshots and timestamps are separate observations, so an IRQ can occur
between them. `latched_irq` is the timestamp assigned to that press and
`irq_consumed_at` records when it was consumed. Compare the IRQ history,
previous unpressed read, and the press's `NAV_TIMING irq` / `press` markers
before interpreting IRQ-to-press as a real delay.
An IRQ can also occur after `read_end` but before the latch is consumed; in
that case the latch must not be treated as the cause of the completed read.

The history keeps the most recent 128 IRQs. The existing touch and navigation
buffers keep up to 32 records each and report dropped records. Save the dump
promptly and retain the buffer headers; don't treat missing or overwritten
entries as complete. A recorded wait or handler may be unrelated to the IRQ,
and only the latest display wait is retained. Timestamping and history add
diagnostic overhead; repeat with the same build when comparing runs.

## SystemView baseline

The `waveshare_5b_sysview` PlatformIO environment retains the existing
single-task input path and enables SystemView over JTAG. User marker 1
surrounds `readPoints`; marker 2 surrounds the two display-buffer waits.
Task and ISR events and the overflow event are enabled. The timestamp source
is `esp_timer`. Tracing itself adds overhead; measure both comparison builds
with the same trace configuration and reject captures with missing events.

Capture both cores using OpenOCD `esp sysview start` with two output files,
then `esp sysview stop`. OpenOCD detected both JTAG targets after the Espressif
driver was installed, but an idle capture produced incomplete blocks and
unsupported event errors and OpenOCD crashed. The capture is invalid. The user
also reported a completely unstable display image; the cause is unknown.
Tracing is paused, and simultaneous operation with DreamApp has not been
verified. Do not open a serial monitor on COM3.
The output can be examined with Espressif's `sysviewtrace_proc.py --dump-events`
or a compatible SystemView viewer. CPU execution inside the marked interval
requires accounting for task switches and interrupts; elapsed marker time is
not the same as CPU time, and an ISR on another core must not be attributed
to the read without evidence.

ESP-IDF 5.4.0 recommends OpenOCD `v0.12.0-esp32-20241016`; the failed
capture used `v0.12.0-esp32-20260831`. For a future approved test, specify
`1` explicitly after both output paths to select the non-blocking poll period
and allow `esp sysview stop`. Both releases default to `0` in their source,
despite the ESP-IDF 5.4 documentation saying `1`. The failed capture used
`0`; neither the polling setting nor the version has been shown to cause the
display instability or incomplete blocks. First check the firmware alone,
then the JTAG connection, before attempting another capture. In a subsequent
test the user observed a stable welcome screen both without JTAG and with
OpenOCD 20241016 connected but tracing disabled; both cores reported running.
Page rendering and a valid trace still need separate verification.
An approved idle capture with OpenOCD 20241016 and explicit `1` ms polling
again reported incomplete blocks and unsupported events, then OpenOCD crashed.
The stop command was not confirmed and this capture is invalid. The version
and polling change alone did not resolve the problem; tracing remains paused.

The separate touch-task variant is not yet implemented. In particular, the
GT911 driver's zero-point result may mean either no new data or no touch;
the variant must not treat a missing fresh sample as a verified release.

## Header clock size test firmware

The `waveshare_5b_diagnostics` test build reports version `0.1.1` and adds
`header-clock-size-v1` with 50%, 75% and 100% sizes. Its firmware image is
`.pio\build\waveshare_5b_diagnostics\firmware.bin`, SHA-256
`FC2BE3A8F453F7A50F22123CD8F2EC746F8F35FAE73F25B4CAA74C62E4F4CF94`.
The PlatformIO build, clock protocol and font tests passed. SystemView is not
enabled in this build. With user approval the image was written to the factory
partition at 0x10000 and verified by esptool. The actual partition table and
the existing rollback image were checked beforehand; no new flash backup was
made. The user confirmed that all three clock sizes work and the display is
stable, and designated this exact firmware as the recovery baseline. This
observation does not constitute a complete regression test.

## Adaptive page cache firmware 0.1.2

Firmware `0.1.2` was built from
the `0.1.1` diagnostic baseline. With a compatible DreamApp, it adds
revisioned footer events, background page prefetch, cancellation, and
transactional pins in the existing 12-entry RAM page cache. Prefetch does
not present the page. A normal page load clears old pins; a connected app
with adaptive caching enabled can install an updated pin set. When adaptive
caching is disabled, background prefetch stops, and the next normal page
load removes the old pins. Ordinary page and icon caching remain separate.

The extra cache capabilities are advertised only when the page cache is
available on USB. Enabling adaptive caching also requires DreamApp's
`icon-cache-v2` and revisioned footer capabilities. On 2026-12-25 the image
was written to the factory app partition with user approval and verified
with `verify_flash`. The device responded with version `0.1.2` and the
adaptive-cache capabilities. The user confirmed the stability of `0.1.2`
and selected it as the new recovery and development baseline on 2026-12-25.
This confirmation is not a full regression test of navigation and all cache
behaviors. The separate `0.1.1` recovery image remains available; obtain
explicit approval before any future flash and follow the recovery procedure.

The diagnostic build produced a 1,083,984-byte `firmware.bin` with SHA-256
`412CEE3966972284D625C428CE05B1D81B8A19DEBA9B7D386CC469169D2991F9`.
This identifies the tested build, not a byte-for-byte reproducibility claim.

Build with:

```
platformio run --project-dir firmware --environment waveshare_5b_diagnostics
```

Verify enable/disable, cache misses and hits,
foreground navigation during prefetch, footer changes during a press,
disconnect/reconnect, and all three clock sizes. Do not count a build or
host-only tests as confirmation of device behavior.

## Firmware record

`NAV_TIMING` timestamps are microseconds from the firmware's monotonic clock.
Subtract timestamps only within the same firmware record. The record includes:

- input: `irq`, `press`, `lvgl_pressed`, `release`, `clicked`
- request: `request`, `tx_start`, `sent`, `request_transfer`
- host response and cache: `response`, `cache_lookup_start`,
  `cache_lookup_end`, `cache`, `page_transfer`
- page data and render: `first_page_frame`, `commit`, `setup`, `refresh`,
  `first_flush`, `swap`, `wait_start`, `vsync1`, `vsync2`, `ready`

`irq` is the touch interrupt timestamp. `press` is the first completed touch
read that reports a pressed state, not the physical contact onset.
`sent` means the USB Serial/JTAG driver's write call returned; it is not a
hardware-bus analyzer timestamp. `response` is the first relevant complete
message parsed by firmware (`PAGE_LOAD` when caching is active, otherwise the
first page-begin frame). `ready` is LVGL refresh completion, not a photodiode
measurement of visible pixels.

## Paired DreamApp data

DreamApp should log per operation using a host monotonic clock and include
both the incoming request transfer ID and the generated page transfer ID.
Record request receive, page preparation/encoding, cache-query write and reply,
each data-frame write/acknowledgement, and `PAGE_OK`. Firmware and host
monotonic timestamps have different origins and must not be subtracted from
each other. Pair records by request/page transfer IDs; compare durations
measured within each process.

## Scenarios

Run each scenario after connecting the diagnostic firmware to the matching
measurement DreamApp. Do not open a second serial monitor while DreamApp is
connected. Record the app log and the exact page index for every trial.

1. **Cold page-cache MISS:** after one device boot, navigate to an as-yet
   unvisited page. Verify `cache=miss`, a page transfer ID, a first page frame,
   commit, setup, and refresh markers. Repeat with different unseen pages;
   rebooting clears the RAM trace buffer.
2. **Warm page-cache HIT:** after a page has completed and been cached, leave
   it and navigate back to the same unchanged page. Verify `cache=hit`, no
   transferred page-begin frame, and commit/setup/render markers.
3. **Icon-heavy MISS:** choose an unseen page with multiple icons. Verify the
   app's frame/byte counts and per-frame flow-control waits, then compare
   `response` → `first_page_frame` → `commit` on firmware.
4. **Short tap versus held press:** perform 10 short taps and 10 deliberate
   holds on valid next/previous controls. Keep the device stationary. This
   separates IRQ/read/pressed/click handling from user-selected hold duration.
5. **Repeated alternating navigation:** make 10 MISS/HIT pairs where possible,
   alternating between two pages. This exercises cache state and catches
   transfer-ID mixups.
6. **Idle control:** leave the page untouched for 30 seconds. No navigation
   record should be created.
7. **Connection/error control:** disconnect DreamApp before a page request,
   then reconnect and retry. A failed request must not be reported as a
   successful complete navigation.

For each trial, retain the full raw logs. Summarize minimum, mean, and
maximum by scenario; identify failed/incomplete records and report their count
separately. Do not combine cache HIT and MISS statistics for post-decision
intervals.
