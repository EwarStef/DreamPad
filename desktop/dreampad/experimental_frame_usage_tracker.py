"""Collect usage from confirmed frames or, optionally, acknowledged page transfers."""

from collections import OrderedDict
import time
from uuid import uuid4

from PySide6.QtCore import QObject, Signal

from dreampad.adaptive_cache import PageRef
from .experimental_usage_collector import ExperimentalUsageCollector


class ExperimentalFrameUsageTracker(QObject):
    failed = Signal(str)

    def __init__(self, window, probe, collector: ExperimentalUsageCollector, *,
                 count_acknowledged: bool = False) -> None:
        super().__init__(window)
        self.window = window
        self.probe = probe
        self.collector = collector
        self.pending: OrderedDict[str, tuple[PageRef, int]] = OrderedDict()
        self.early: OrderedDict[str, tuple[int, bool]] = OrderedDict()
        self.finished: OrderedDict[str, None] = OrderedDict()
        self.deferred: list[tuple[PageRef, float]] = []
        self._session: str | None = None
        self._paused = False
        self._diagnostics_available = hasattr(probe, "frame_completed") and hasattr(probe, "frame_skipped")
        self._count_acknowledged = count_acknowledged
        collector.failed.connect(self.failed)
        probe.connection_established.connect(self._connected)
        probe.capabilities_changed.connect(self._capabilities_changed)
        probe.page_sent.connect(self._page_sent)
        if self._diagnostics_available:
            probe.frame_completed.connect(self._frame_completed)
            probe.frame_skipped.connect(self._frame_skipped)
        if count_acknowledged and probe.connected:
            self._start_session(preserve_page=not self._diagnostics_available)

    def _connected(self, _port: str) -> None:
        self.pending.clear()
        self.early.clear()
        self.finished.clear()
        if self._paused or not (self._diagnostics_available or self._count_acknowledged):
            return
        self._start_session(preserve_page=self._count_acknowledged and not self._diagnostics_available)

    def _start_session(self, *, preserve_page: bool = False) -> None:
        try:
            session = uuid4().hex
            source = "diagnostic" if self._diagnostics_available else "acknowledged"
            self.collector.begin_session(session, source=source, preserve_page=preserve_page)
        except (RuntimeError, ValueError) as exc:
            self.failed.emit(f"Cannot start usage statistics: {exc}")
            self._session = None
            return
        self._session = session
        while self.deferred:
            page, timestamp = self.deferred[0]
            try:
                self.collector.record(page, timestamp, session_id=session)
            except (RuntimeError, ValueError) as exc:
                self.failed.emit(f"Cannot record deferred page usage: {exc}")
                return
            self.deferred.pop(0)

    def pause(self) -> None:
        if self._paused:
            return
        if self.pending or self.deferred:
            raise RuntimeError("Cannot pause while diagnostic frames are pending")
        self._paused = True
        self._session = None
        self.early.clear()
        self.finished.clear()

    def resume(self) -> None:
        if not self._paused:
            return
        self._paused = False
        if (self._diagnostics_available or self._count_acknowledged) and (self.probe.connected or self.deferred):
            self._start_session(preserve_page=True)

    def close(self) -> None:
        self.pause()
        self.collector.failed.disconnect(self.failed)
        self.probe.connection_established.disconnect(self._connected)
        self.probe.capabilities_changed.disconnect(self._capabilities_changed)
        self.probe.page_sent.disconnect(self._page_sent)
        if self._diagnostics_available:
            self.probe.frame_completed.disconnect(self._frame_completed)
            self.probe.frame_skipped.disconnect(self._frame_skipped)

    def _capabilities_changed(self, _capabilities) -> None:
        if not self.probe.connected:
            self.pending.clear()
            self.early.clear()
            self.finished.clear()
            self._session = None

    def _page_sent(self, _message: str) -> None:
        if not self._diagnostics_available:
            if not self._count_acknowledged or self._paused or not self.probe.connected or self._session is None:
                return
            displayed = self.window._displayed_page
            if displayed is None:
                return
            transfer, page_key, _count = displayed
            if transfer in self.finished:
                return
            self.finished[transfer] = None
            if len(self.finished) > 64:
                self.finished.popitem(last=False)
            try:
                self.collector.record_acknowledged(
                    PageRef(page_key[0], page_key[6]), time.time(), session_id=self._session,
                )
            except (RuntimeError, ValueError) as exc:
                self.failed.emit(f"Cannot record acknowledged page usage: {exc}")
            return
        if self._session is None and not self._paused:
            return
        displayed = self.window._displayed_page
        if displayed is None:
            return
        transfer, page_key, _count = displayed
        if transfer in self.finished:
            return
        profile_id, index, page_id = page_key[0], page_key[1], page_key[6]
        self.pending[transfer] = (PageRef(profile_id, page_id), index)
        early = self.early.pop(transfer, None)
        if early is not None:
            self._apply_frame(transfer, early[0], early[1])
        if len(self.pending) > 32:
            self.pending.popitem(last=False)
            self.failed.emit("A page completion was not observed; its usage was not counted")

    def _frame_completed(self, transfer: str, page_index: int) -> None:
        self._frame_event(transfer, page_index, True)

    def _frame_skipped(self, transfer: str, page_index: int, _status: str) -> None:
        self._frame_event(transfer, page_index, False)

    def _frame_event(self, transfer: str, page_index: int, completed: bool) -> None:
        if (self._session is None and not self._paused) or not self.probe.connected:
            return
        if transfer in self.finished:
            return
        if transfer not in self.pending:
            self.early[transfer] = (page_index, completed)
            if len(self.early) > 32:
                self.early.popitem(last=False)
                self.failed.emit("A page completion could not be matched to its transfer")
            return
        self._apply_frame(transfer, page_index, completed)

    def _apply_frame(self, transfer: str, page_index: int, completed: bool) -> None:
        entry = self.pending.pop(transfer, None)
        if entry is None:
            raise RuntimeError("Cannot correlate a page completion without a pending transfer")
        self.finished[transfer] = None
        if len(self.finished) > 64:
            self.finished.popitem(last=False)
        page, expected_index = entry
        if page_index != expected_index:
            self.failed.emit("Page completion index mismatch; usage was not counted")
            return
        if not completed:
            return
        if self._paused:
            if len(self.deferred) >= 32:
                self.failed.emit("Deferred page usage queue is full; usage was not counted")
            else:
                self.deferred.append((page, time.time()))
            return
        try:
            if self._session is None:
                raise RuntimeError("Usage session is not active")
            self.collector.record(page, time.time(), session_id=self._session)
        except (RuntimeError, ValueError) as exc:
            self.failed.emit(f"Cannot record page usage: {exc}")
