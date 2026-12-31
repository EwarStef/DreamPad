"""Event-loop-driven snapshot transfers for the isolated USB experiment."""

import time

from PySide6.QtCore import QTimer, Signal

from dreampad.profiles import Button, Page
from .experimental_pin_probe import ExperimentalPinProbe
from .experimental_snapshot_bundle import SnapshotBundle
from .experimental_snapshot_sync import (
    SnapshotCancelled, SnapshotProgress, SnapshotSyncError, snapshot_timeout_seconds, synchronization_steps,
)


class ExperimentalSnapshotProbe(ExperimentalPinProbe):
    snapshot_finished = Signal(object, bool)
    snapshot_failed = Signal(str)
    snapshot_progress = Signal(object)
    local_frame = Signal(bytes)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._snapshot_steps = None
        self._snapshot_capability: str | None = None
        self._snapshot_cancelled = False
        self._snapshot_page_deferred = False
        self._snapshot_last_progress: SnapshotProgress | None = None
        self._snapshot_last_progress_at = 0.0
        self.local_control_active = False
        self.local_navigation_active = False
        self._snapshot_timer = QTimer(self)
        self._snapshot_timer.setSingleShot(True)
        self._snapshot_timer.timeout.connect(self._snapshot_timeout)
        self._snapshot_total_timer = QTimer(self)
        self._snapshot_total_timer.setSingleShot(True)
        self._snapshot_total_timer.timeout.connect(self._snapshot_total_timeout)
        self._snapshot_keepalive_timer = QTimer(self)
        self._snapshot_keepalive_timer.setInterval(3000)
        self._snapshot_keepalive_timer.timeout.connect(self._snapshot_keepalive)
        self.capabilities_changed.connect(self._snapshot_capabilities_changed)

    @property
    def snapshot_active(self) -> bool:
        return self._snapshot_steps is not None

    def prefetch_ready(self) -> bool:
        return not self.snapshot_active and not self.local_control_active and super().prefetch_ready()

    def begin_snapshot_sync(self, bundle: SnapshotBundle) -> None:
        if (self.snapshot_active or self.local_control_active or self.pin_active or not self.port.isOpen() or not self.connected
                or self.session_nonce is None
                or not self.capabilities.intersection({"snapshot-sync-v1", "snapshot-sync-v2"})
                or not super().prefetch_ready() or self.prefetch_active or self.pending is not None
                or self.pending_transfer is not None or self.pending_footer_transfer is not None
                or self.awaiting_footer_state is not None or self.pending_display_brightness is not None
                or self.pending_page_display is not None):
            raise RuntimeError("Snapshot synchronization is unavailable while the device is busy or unsupported")
        capability = "snapshot-sync-v2" if "snapshot-sync-v2" in self.capabilities else "snapshot-sync-v1"
        durable = capability == "snapshot-sync-v2"
        timeout = snapshot_timeout_seconds(bundle, durable)
        self._snapshot_cancelled = False
        self._snapshot_last_progress = None
        self._snapshot_last_progress_at = 0.0
        self._snapshot_capability = capability
        self._snapshot_steps = synchronization_steps(
            bundle, self.session_nonce, lambda: self._snapshot_cancelled,
            durable=durable, progress=self._snapshot_report,
        )
        self._snapshot_total_timer.start(timeout * 1000)
        self._advance_snapshot(None)
        if self.snapshot_active:
            self._snapshot_keepalive_timer.start()

    def cancel_snapshot_sync(self) -> None:
        if self.snapshot_active:
            self._snapshot_cancelled = True

    def _snapshot_report(self, progress: SnapshotProgress) -> None:
        now = time.monotonic()
        previous = self._snapshot_last_progress
        if (previous is None or progress.phase != previous.phase
                or progress.completed_objects != previous.completed_objects
                or now - self._snapshot_last_progress_at >= 0.25):
            self._snapshot_last_progress = progress
            self._snapshot_last_progress_at = now
            self.snapshot_progress.emit(progress)

    def _advance_snapshot(self, response: bytes | None) -> None:
        steps = self._snapshot_steps
        if steps is None:
            return
        try:
            frame = next(steps) if response is None else steps.send(response)
        except SnapshotCancelled:
            self._finish_snapshot(cancelled=True, resume_page=True)
            return
        except SnapshotSyncError as exc:
            self._finish_snapshot(error=f"Snapshot synchronization failed: {exc}", resume_page=exc.recoverable)
            if not exc.recoverable:
                self.close()
            return
        except ValueError as exc:
            self._finish_snapshot(error=f"Snapshot synchronization failed: {exc}")
            self.close()
            return
        except StopIteration as finished:
            self._finish_snapshot(generation=finished.value, cancelled=self._snapshot_cancelled, resume_page=True)
            return
        if self.port.write(frame) != len(frame):
            self._finish_snapshot(error=f"Cannot send snapshot: {self.port.errorString()}")
            self.close()
            return
        self._snapshot_timer.start(120000 if frame.startswith(b"DREAMPAD/1 SNAP_FINISH ") else 15000)

    def _finish_snapshot(self, *, generation: int = 0, cancelled: bool = False,
                         error: str | None = None, resume_page: bool = False) -> None:
        steps, self._snapshot_steps = self._snapshot_steps, None
        self._snapshot_capability = None
        self._snapshot_timer.stop()
        self._snapshot_total_timer.stop()
        self._snapshot_keepalive_timer.stop()
        if steps is None:
            return
        steps.close()
        if resume_page and self._snapshot_page_deferred:
            self._snapshot_page_deferred = False
            if self.pending_transfer is not None and self.pending_frames:
                self.transfer_deadline = time.monotonic() + 10
                if not self.flow_control:
                    self.transfer_timer.start()
                super().start_page_frames()
        if error is not None:
            self.snapshot_failed.emit(error)
        else:
            self.snapshot_finished.emit(generation, cancelled)

    def _snapshot_timeout(self) -> None:
        self._finish_snapshot(error="Device did not acknowledge the snapshot transfer")
        self.close()

    def _snapshot_total_timeout(self) -> None:
        self._finish_snapshot(error="Snapshot transfer exceeded its total time limit")
        self.close()

    def _snapshot_keepalive(self) -> None:
        if not self.snapshot_active or self.session_nonce is None:
            return
        frame = f"DREAMPAD/1 SNAP_KEEPALIVE {self.session_nonce}\n".encode("ascii")
        if self.port.write(frame) != len(frame):
            self._finish_snapshot(error=f"Cannot keep snapshot session alive: {self.port.errorString()}")
            self.close()

    def _snapshot_capabilities_changed(self, capabilities: frozenset[str]) -> None:
        if self.snapshot_active and self._snapshot_capability not in capabilities:
            self._finish_snapshot(error="Snapshot synchronization is no longer available")
            self.close()

    def handle_line(self, line: bytes) -> None:
        if line.split(b" ", 2)[:2] in (
            [b"DREAMPAD/1", b"LOCAL_PAGE"], [b"DREAMPAD/1", b"LOCAL_ARM_OK"],
            [b"DREAMPAD/1", b"LOCAL_ARM_ERROR"], [b"DREAMPAD/1", b"LOCAL_DISARM_OK"],
            [b"DREAMPAD/1", b"LOCAL_DISARM_BUSY"], [b"DREAMPAD/1", b"LOCAL_DISARM_ERROR"],
            [b"DREAMPAD/1", b"LOCAL_PLAN_OK"], [b"DREAMPAD/1", b"LOCAL_PLAN_BUSY"],
            [b"DREAMPAD/1", b"LOCAL_PLAN_ERROR"],
        ):
            self.local_frame.emit(line)
            return
        if self.snapshot_active and line.startswith(b"DREAMPAD/1 SNAP_RESULT "):
            self._snapshot_timer.stop()
            self._advance_snapshot(line)
            return
        if self.snapshot_active and line.split(b" ", 2)[:2] in (
            [b"DREAMPAD/1", b"PAGE_REQUEST"], [b"DREAMPAD/1", b"HOME_REQUEST"],
            [b"DREAMPAD/1", b"PAGE_SELECT"], [b"DREAMPAD/1", b"PROFILE_SELECT"],
            [b"DREAMPAD/1", b"FOOTER_PRESS"], [b"DREAMPAD/1", b"FOOTER_PRESS_V2"],
            [b"DREAMPAD/1", b"TILE_PRESS"], [b"DREAMPAD/1", b"TILE_LONG"],
        ):
            self.cancel_snapshot_sync()
        super().handle_line(line)

    def send_page(self, page: Page, page_index: int, page_count: int,
                  buttons: tuple[Button, ...], *, home: bool = False) -> None:
        self.cancel_snapshot_sync()
        super().send_page(page, page_index, page_count, buttons, home=home)

    def start_page_frames(self) -> None:
        if self.snapshot_active:
            self.cancel_snapshot_sync()
            self._snapshot_page_deferred = True
            self.transfer_timer.stop()
            return
        super().start_page_frames()

    def poll(self) -> None:
        if not self.snapshot_active and not self.local_control_active:
            super().poll()

    def close(self) -> None:
        self._finish_snapshot(error="Snapshot synchronization interrupted by disconnect")
        self._snapshot_page_deferred = False
        self.local_control_active = False
        super().close()
