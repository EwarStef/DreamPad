"""Opt-in snapshot preparation and synchronization for the isolated experiment."""

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
import secrets
import time

from PySide6.QtCore import QObject, QTimer, Signal

from dreampad.adaptive_cache import PageRef
from dreampad.profiles import is_home_page
from .experimental_prefetch_controller import ExperimentalPrefetchController
from .experimental_snapshot_bundle import SnapshotBundle, prepare_snapshot
from .experimental_snapshot_probe import ExperimentalSnapshotProbe
from .experimental_snapshot_sync import SnapshotProgress
from .prefetch_scheduler import PrefetchTarget

_QUIET_SECONDS = 5.0
_MIN_ATTEMPT_INTERVAL_SECONDS = 60.0
_MAX_BUNDLE_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class SnapshotRequest:
    targets: tuple[tuple[PageRef, PrefetchTarget], ...]
    stamps: tuple[tuple[str, int, int], ...]
    icon_base: Path
    theme: str
    capabilities: frozenset[str]


@dataclass(frozen=True)
class PublishedSnapshot:
    request: SnapshotRequest
    revision: str
    generation: int


def _prepare(request: SnapshotRequest) -> SnapshotBundle:
    background = None
    if "icon-background-v1" in request.capabilities:
        background = "#0b112b" if request.theme == "dark" else "#f2f5ff"
    return prepare_snapshot(
        secrets.token_hex(16), request.targets, icon_base=request.icon_base,
        clock_supported="clock-v1" in request.capabilities, icon_background=background,
        max_bytes=_MAX_BUNDLE_BYTES,
    )


class ExperimentalSnapshotController(QObject):
    failed = Signal(str)
    synchronized = Signal(int)
    invalidated = Signal()
    progress = Signal(str)

    def __init__(self, prefetch: ExperimentalPrefetchController, probe: ExperimentalSnapshotProbe) -> None:
        super().__init__(prefetch)
        if prefetch.probe is not probe:
            raise ValueError("Snapshot and prefetch controllers require the same device")
        self.prefetch = prefetch
        self.probe = probe
        self.enabled = False
        self.closed = False
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dreampad-snapshot")
        self.request: SnapshotRequest | None = None
        self.changed_at = 0.0
        self.job: Future[SnapshotBundle] | None = None
        self.job_request: SnapshotRequest | None = None
        self.bundle: SnapshotBundle | None = None
        self.inflight: SnapshotRequest | None = None
        self.synced: SnapshotRequest | None = None
        self.published: PublishedSnapshot | None = None
        self.failed_request: SnapshotRequest | None = None
        self.last_error = ""
        self.last_attempt: float | None = None
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._advance)
        prefetch.window.timer.timeout.connect(self.refresh)
        probe.snapshot_finished.connect(self._finished)
        probe.snapshot_failed.connect(self._failed)
        probe.snapshot_progress.connect(self._progress)

    def _progress(self, progress: SnapshotProgress) -> None:
        self.progress.emit(
            f"Snapshot {progress.phase}: {progress.completed_objects}/{progress.total_objects} objects, "
            f"{progress.completed_bytes}/{progress.total_bytes} bytes acknowledged or reused, "
            f"{progress.transferred_bytes} bytes transferred"
        )

    def set_enabled(self, enabled: bool) -> None:
        if self.closed:
            raise RuntimeError("Snapshot controller is closed")
        if enabled == self.enabled:
            return
        self.enabled = enabled
        self.request = None
        self.bundle = None
        self.synced = None
        self._invalidate()
        self.failed_request = None
        self.last_error = ""
        if not enabled:
            self.timer.stop()
            self.probe.cancel_snapshot_sync()
        else:
            self.timer.start()
            self.refresh()

    def close(self) -> None:
        if self.closed:
            return
        self.set_enabled(False)
        self.closed = True
        self.executor.shutdown(wait=True, cancel_futures=True)

    def _finished(self, generation: int, cancelled: bool) -> None:
        request, self.inflight = self.inflight, None
        if request is None:
            return
        bundle = self.bundle
        self.bundle = None
        if not cancelled and self.enabled and request == self.request:
            try:
                latest = self._inputs()
            except (OSError, ValueError) as exc:
                self.request = None
                self._invalidate()
                self._report(f"Cannot verify published snapshot: {exc}")
                return
            if latest != request or not self.probe.connected or not self.probe.port.isOpen():
                self.request = latest
                self.changed_at = time.monotonic()
                self._invalidate()
                return
            if (bundle is None or len(bundle.manifest) < 24 or bundle.manifest[:8] != b"DPMAN001"
                    or not 1 <= generation < 1 << 64):
                self.failed_request = request
                self._report("Published snapshot has invalid revision metadata")
                return
            self.published = PublishedSnapshot(request, bundle.manifest[8:24].hex(), generation)
            self.synced = request
            self.synchronized.emit(generation)
        else:
            self.changed_at = time.monotonic()

    def _failed(self, message: str) -> None:
        request, self.inflight = self.inflight, None
        if request is not None:
            self.bundle = None
            self.failed_request = request
            self._report(message)

    def _report(self, message: str) -> None:
        if message != self.last_error:
            self.last_error = message
            self.failed.emit(message)

    def _invalidate(self) -> None:
        if self.published is not None:
            self.published = None
            self.invalidated.emit()

    def _can_start(self) -> bool:
        probe = self.probe
        return (
            probe.port.isOpen() and probe.connected
            and bool(probe.capabilities.intersection({"snapshot-sync-v1", "snapshot-sync-v2"}))
            and not probe.snapshot_active and not probe.pin_active and not probe.prefetch_active
            and probe.prefetch_ready() and probe.pending is None and probe.pending_transfer is None
            and probe.pending_footer_transfer is None and probe.awaiting_footer_state is None
            and probe.pending_display_brightness is None and probe.pending_page_display is None
        )

    def _advance(self) -> None:
        if self.closed or not self.enabled:
            return
        if ((self.job is not None and self.job.done())
                or (self.request is not None and (not self.probe.connected or not self.probe.port.isOpen()))
                or (self.bundle is not None and self.inflight is None and self._can_start())):
            self.refresh()

    def _inputs(self) -> SnapshotRequest:
        window, probe = self.prefetch.window, self.probe
        targets = tuple(
            (PageRef(profile.id, page.id),
             PrefetchTarget(page, index, len(profile.pages), window.device_page_buttons(profile, index),
                            is_home_page(profile, index)))
            for profile in window.profiles if profile.enabled
            for index, page in enumerate(profile.pages)
        )
        if len(targets) > 4096:
            raise ValueError("Snapshot exceeds the 4096-page manifest limit")
        stamps = self.prefetch._icon_stamps(tuple(target for _, target in targets))
        if probe.session_nonce is None:
            raise ValueError("Snapshot synchronization requires an active session")
        return SnapshotRequest(targets, stamps, probe.icon_base,
                               probe.device_theme, frozenset(probe.capabilities))

    def refresh(self) -> None:
        if self.closed or not self.enabled:
            return
        probe = self.probe
        if probe.port.isOpen() and probe.connected and not probe.capabilities and self.inflight is None:
            return
        if (not probe.port.isOpen() or not probe.connected
                or not probe.capabilities.intersection({"snapshot-sync-v1", "snapshot-sync-v2"})):
            if self.request is not None:
                self.request = None
                self.bundle = None
                self.synced = None
                self._invalidate()
                self.failed_request = None
                probe.cancel_snapshot_sync()
            return
        try:
            request = self._inputs()
        except (OSError, ValueError) as exc:
            self.request = None
            self.bundle = None
            self.failed_request = None
            self._invalidate()
            probe.cancel_snapshot_sync()
            self._report(f"Cannot prepare snapshots: {exc}")
            return
        if request != self.request:
            self._invalidate()
            self.request = request
            self.changed_at = time.monotonic()
            self.bundle = None
            self.failed_request = None
            probe.cancel_snapshot_sync()
        if self.job is not None and self.job.done():
            job, job_request = self.job, self.job_request
            self.job, self.job_request = None, None
            try:
                bundle = job.result()
            except (OSError, ValueError, RuntimeError, MemoryError) as exc:
                if job_request == request:
                    self.failed_request = request
                    self._report(f"Cannot prepare snapshots: {exc}")
            else:
                if job_request == request:
                    self.bundle = bundle
        if (not request.targets or self.inflight is not None or request == self.synced or request == self.failed_request
                or time.monotonic() - self.changed_at < _QUIET_SECONDS
                or (self.last_attempt is not None
                    and time.monotonic() - self.last_attempt < _MIN_ATTEMPT_INTERVAL_SECONDS)):
            return
        if self.bundle is None:
            if self.job is None:
                self.job_request = request
                self.progress.emit("Preparing snapshot pages and icons")
                self.job = self.executor.submit(_prepare, request)
            return
        if not self._can_start():
            return
        self.inflight = request
        self.last_attempt = time.monotonic()
        try:
            probe.begin_snapshot_sync(self.bundle)
        except (RuntimeError, ValueError) as exc:
            self.inflight = None
            self.failed_request = request
            self._report(f"Cannot start snapshot synchronization: {exc}")
