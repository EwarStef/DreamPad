"""Asynchronous, session-scoped usage collection for the isolated experiment."""

from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
import sqlite3
from typing import Callable, Literal

from PySide6.QtCore import QObject, QTimer, Signal

from dreampad.adaptive_cache import Activation, PageRef, Usage, UsageStore


class ExperimentalUsageCollector(QObject):
    failed = Signal(str)
    updated = Signal()
    confirmed = Signal(str, object)

    def __init__(self, path: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dreampad-usage")
        self._store: UsageStore | None = None
        self._session: str | None = None
        self._source: Literal["diagnostic", "acknowledged", "local"] | None = None
        self._sequence = 0
        self._futures: list[tuple[Future, tuple[tuple[str, int], ...]]] = []
        self._pending_events: list[Activation] = []
        self._pending_confirmations: list[tuple[str, int]] = []
        self._last_event: Activation | None = None
        self._persisted_sequence = 0
        self._failed = False
        self.page_usage: dict[PageRef, Usage] = {}
        self.profile_usage: dict[str, Usage] = {}
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._collect)
        self._submit(lambda: self._open(path))

    def _open(self, path: Path) -> tuple[dict[PageRef, Usage], dict[str, Usage]]:
        self._store = UsageStore(path)
        return self._snapshot()

    def _snapshot(self) -> tuple[dict[PageRef, Usage], dict[str, Usage]]:
        if self._store is None:
            raise RuntimeError("Usage store is not open")
        return self._store.pages(), self._store.profiles()

    def _submit(self, operation: Callable, confirmations: tuple[tuple[str, int], ...] = ()) -> None:
        if self._failed:
            raise RuntimeError("Usage collection is unavailable")
        if len(self._futures) >= 128:
            self._failed = True
            raise RuntimeError("Usage statistics queue is full")
        self._futures.append((self._executor.submit(operation), confirmations))
        self._timer.start()

    def begin_session(self, session_id: str, *, source: Literal["diagnostic", "acknowledged", "local"],
                      preserve_page: bool = False) -> None:
        if not session_id or source not in ("diagnostic", "acknowledged", "local"):
            raise ValueError("Invalid usage session or source")
        if self._session == session_id:
            if self._source != source:
                raise ValueError("Cannot change the source of a usage session")
            return
        self._flush_records()

        def begin() -> None:
            if self._store is None:
                raise RuntimeError("Usage store is not open")
            self._store.begin_session(session_id, preserve_page=preserve_page)

        self._submit(begin)
        self._session = session_id
        self._source = source
        self._sequence = 0
        self._last_event = None
        self._persisted_sequence = 0

    def _require_session(self, session_id: str, source: Literal["diagnostic", "acknowledged", "local"]) -> None:
        if self._session is None or session_id != self._session:
            raise ValueError("Usage event belongs to a stale session")
        if self._source != source:
            raise ValueError("Usage event has the wrong source")
        if self._failed:
            raise RuntimeError("Usage collection is unavailable")

    def record(self, page: PageRef, timestamp: float, *, session_id: str) -> None:
        self._record(page, timestamp, session_id=session_id, source="diagnostic")

    def record_acknowledged(self, page: PageRef, timestamp: float, *, session_id: str) -> None:
        self._record(page, timestamp, session_id=session_id, source="acknowledged")

    def _record(self, page: PageRef, timestamp: float, *, session_id: str,
                source: Literal["diagnostic", "acknowledged"]) -> None:
        self._require_session(session_id, source)
        sequence = self._sequence + 1
        event = Activation(session_id, sequence, page, timestamp)
        self._pending_events.append(event)
        self._sequence = sequence
        self._last_event = event
        if len(self._pending_events) >= 32:
            self._flush_records()
        else:
            self._timer.start()

    def record_confirmed(self, page: PageRef, timestamp: float, sequence: int, *, session_id: str) -> None:
        self._require_session(session_id, "local")
        if type(sequence) is not int or not 1 <= sequence <= 0x7FFFFFFFFFFFFFFF:
            raise ValueError("Invalid activation sequence")
        event = Activation(session_id, sequence, page, timestamp)
        if sequence == self._sequence:
            if self._last_event is None or self._last_event.page != page:
                raise ValueError("Conflicting activation for an existing sequence")
            if sequence <= self._persisted_sequence:
                self.confirmed.emit(session_id, sequence)
            return
        if sequence != self._sequence + 1:
            raise ValueError("Activation sequence has a gap")
        self._pending_events.append(event)
        self._pending_confirmations.append((session_id, sequence))
        self._last_event = event
        self._sequence = sequence
        if len(self._pending_events) >= 32:
            self._flush_records()
        else:
            self._timer.start()

    def _flush_records(self) -> None:
        if not self._pending_events:
            return
        events = tuple(self._pending_events)
        confirmations = tuple(self._pending_confirmations)

        def save() -> tuple[dict[PageRef, Usage], dict[str, Usage]]:
            if self._store is None:
                raise RuntimeError("Usage store is not open")
            self._store.record(events)
            return self._snapshot()

        self._submit(save, confirmations)
        self._pending_events.clear()
        self._pending_confirmations.clear()

    def _collect(self) -> None:
        if not self._failed:
            try:
                self._flush_records()
            except RuntimeError as exc:
                self.failed.emit(f"Usage statistics unavailable: {exc}")
                self._timer.stop()
                return
        while self._futures and self._futures[0][0].done():
            future, confirmations = self._futures.pop(0)
            try:
                result = future.result()
            except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
                self._failed = True
                self.failed.emit(f"Usage statistics unavailable: {exc}")
                self._timer.stop()
                return
            if result is not None:
                self.page_usage, self.profile_usage = result
                self.updated.emit()
            for session, sequence in confirmations:
                if session == self._session:
                    self._persisted_sequence = max(self._persisted_sequence, sequence)
                    self.confirmed.emit(session, sequence)
        if not self._futures:
            self._timer.stop()

    def close(self) -> None:
        self._timer.stop()
        if self._failed and self._pending_events:
            self.failed.emit("Usage statistics unavailable: pending events could not be saved")
        elif not self._failed:
            try:
                self._flush_records()
            except RuntimeError as exc:
                self.failed.emit(f"Usage statistics unavailable: {exc}")

        def close_store() -> None:
            if self._store is not None:
                self._store.close()

        closing = self._executor.submit(close_store)
        self._executor.shutdown(wait=True)
        self._collect()
        try:
            closing.result()
        except (OSError, sqlite3.Error, RuntimeError) as exc:
            self.failed.emit(f"Cannot close usage statistics: {exc}")
