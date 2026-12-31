from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Signal

from .experimental_frame_usage_tracker import ExperimentalFrameUsageTracker
from .experimental_pin_probe import ExperimentalPinProbe
from .experimental_prefetch_controller import ExperimentalPrefetchController
from .experimental_usage_collector import ExperimentalUsageCollector

if TYPE_CHECKING:
    from .app import MainWindow


class AdaptiveCacheRuntime(QObject):
    failed = Signal(str)

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        probe = window.device_probe
        if not isinstance(probe, ExperimentalPinProbe):
            raise TypeError("Adaptive caching requires a cache-capable device probe")
        if hasattr(probe, "frame_completed") != hasattr(probe, "frame_skipped"):
            raise ValueError("Incomplete frame completion diagnostics")
        self.closed = False
        self.collector = ExperimentalUsageCollector(window.path.with_name("local-usage.sqlite"), self)
        self.prefetch = ExperimentalPrefetchController(window, probe)
        self.prefetch.enable_usage_ranking(self.collector)
        self.tracker = ExperimentalFrameUsageTracker(window, probe, self.collector, count_acknowledged=True)
        self.prefetch.failed.connect(self.failed)
        self.tracker.failed.connect(self.failed)

    def start(self) -> None:
        if self.closed:
            raise RuntimeError("Adaptive cache runtime is closed")
        self.prefetch.set_enabled(True)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.tracker.close()
        self.prefetch.close()
        self.collector.close()
        self.prefetch.deleteLater()
        self.tracker.deleteLater()
        self.deleteLater()
