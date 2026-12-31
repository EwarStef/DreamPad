from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Signal

from .experimental_frame_usage_tracker import ExperimentalFrameUsageTracker
from .experimental_local_navigation import ExperimentalLocalNavigation
from .experimental_prefetch_controller import ExperimentalPrefetchController
from .experimental_snapshot_controller import ExperimentalSnapshotController
from .experimental_snapshot_probe import ExperimentalSnapshotProbe
from .experimental_usage_collector import ExperimentalUsageCollector

if TYPE_CHECKING:
    from .app import MainWindow


class LocalNavigationRuntime(QObject):
    failed = Signal(str)
    progress = Signal(str)

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        probe = window.device_probe
        if not isinstance(probe, ExperimentalSnapshotProbe):
            raise TypeError("Local navigation requires the snapshot-capable device probe")
        if hasattr(probe, "frame_completed") != hasattr(probe, "frame_skipped"):
            raise ValueError("Incomplete frame completion diagnostics")

        self.closed = False
        self.collector = ExperimentalUsageCollector(window.path.with_name("local-usage.sqlite"), self)
        self.prefetch = ExperimentalPrefetchController(window, probe)
        self.prefetch.enable_usage_ranking(self.collector)
        self.tracker = ExperimentalFrameUsageTracker(window, probe, self.collector)
        self.snapshot = ExperimentalSnapshotController(self.prefetch, probe)
        self.local_navigation = ExperimentalLocalNavigation(
            self.snapshot, probe, self.tracker, self.collector,
        )
        self.prefetch.failed.connect(self.failed)
        self.snapshot.failed.connect(self.failed)
        self.snapshot.progress.connect(self.progress)
        self.local_navigation.failed.connect(self.failed)

    def start(self) -> None:
        if self.closed:
            raise RuntimeError("Local navigation runtime is closed")
        self.prefetch.set_enabled(True)
        self.snapshot.set_enabled(True)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.local_navigation.close()
        self.snapshot.close()
        self.tracker.pause()
        self.collector.close()
        self.prefetch.close()
        self.prefetch.deleteLater()
        self.tracker.deleteLater()
        self.deleteLater()
