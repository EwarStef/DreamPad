from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication
import pytest

from dreampad.adaptive_cache import PageRef, Usage, UsageStore
from dreampad.experimental_frame_usage_tracker import ExperimentalFrameUsageTracker
from dreampad.experimental_usage_collector import ExperimentalUsageCollector


class Probe(QObject):
    connection_established = Signal(str)
    capabilities_changed = Signal(object)
    page_sent = Signal(str)
    frame_completed = Signal(str, int)
    frame_skipped = Signal(str, int, str)

    def __init__(self):
        super().__init__()
        self.connected = False


class Window(QObject):
    def __init__(self):
        super().__init__()
        self._displayed_page = None


def test_without_diagnostics_host_pages_are_not_counted_as_displayed(tmp_path):
    application = QApplication.instance() or QApplication([])
    path = tmp_path / "usage.sqlite"

    class ProbeWithoutDiagnostics(QObject):
        connection_established = Signal(str)
        capabilities_changed = Signal(object)
        page_sent = Signal(str)
        connected = True

    window, probe = Window(), ProbeWithoutDiagnostics()
    collector = ExperimentalUsageCollector(path)
    tracker = ExperimentalFrameUsageTracker(window, probe, collector)
    probe.connection_established.emit("COM-test")
    window._displayed_page = ("t", ("p", 0, "n", (), 1, "buttons", "page"), 1)
    probe.page_sent.emit("sent")
    tracker.pause()
    collector.begin_session("local", source="local")
    collector.record_confirmed(PageRef("p", "local"), 1.0, 1, session_id="local")
    tracker.resume()
    probe.page_sent.emit("sent")
    collector.close()
    store = UsageStore(path)
    try:
        assert set(store.pages()) == {PageRef("p", "local")}
    finally:
        store.close()
    assert application is not None


def test_acknowledged_transfers_train_ranking_without_counting_prefetch_or_stale_replies(tmp_path):
    import time

    from dreampad.adaptive_cache import select_pages
    from dreampad.experimental_pin_probe import ExperimentalPinProbe
    from test_device_probe import FakePort

    application = QApplication.instance() or QApplication([])
    path = tmp_path / "usage.sqlite"
    window, port = Window(), FakePort()
    port.opened = True
    probe = ExperimentalPinProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    collector = ExperimentalUsageCollector(path)
    tracker = ExperimentalFrameUsageTracker(window, probe, collector, count_acknowledged=True)
    popular = PageRef("p", "page-13")
    key = ("p", 13, "name", (), 14, "buttons", popular.page_id)

    # In the real window the page_sent handler sets _displayed_page before the tracker runs.
    probe.page_sent.connect(lambda _message: None)
    window._displayed_page = ("b" * 32, key, 14)
    probe.pending_transfer = ("b" * 32, 13)
    probe.handle_line(f"DREAMPAD/1 PAGE_OK {'c' * 32} {'b' * 32} 13".encode())
    assert probe.pending_transfer is not None
    probe.handle_line(f"DREAMPAD/1 PAGE_OK {'a' * 32} {'b' * 32} 13".encode())
    probe.handle_line(f"DREAMPAD/1 PAGE_OK {'a' * 32} {'b' * 32} 13".encode())
    probe.page_sent.emit("duplicate")

    probe.prefetch_active = True
    probe.pending_transfer = ("d" * 32, 13)
    probe.handle_line(f"DREAMPAD/1 PAGE_OK {'a' * 32} {'d' * 32} 13".encode())
    probe.pending_transfer = ("e" * 32, 13)
    probe.handle_line(f"DREAMPAD/1 PAGE_ERROR {'a' * 32} {'e' * 32} invalid-page".encode())
    tracker.close()
    collector.close()
    probe.close()

    store = UsageStore(path)
    try:
        usage = store.pages()
        assert usage[popular].count == 1
        candidates = [PageRef("p", f"page-{index:02}") for index in range(14)]
        selected = select_pages(
            candidates, current=candidates[0], home=None, home_right=None, footer=(),
            active_profile="p", page_usage=usage, profile_usage=store.profiles(), now=time.time(),
        )
        assert len(selected) == 12
        assert popular in selected
    finally:
        store.close()
    assert application is not None


def test_acknowledged_tracker_restarts_session_after_reconnect(tmp_path):
    application = QApplication.instance() or QApplication([])
    path = tmp_path / "usage.sqlite"

    class ProbeWithoutDiagnostics(QObject):
        connection_established = Signal(str)
        capabilities_changed = Signal(object)
        page_sent = Signal(str)
        connected = True

    window, probe = Window(), ProbeWithoutDiagnostics()
    collector = ExperimentalUsageCollector(path)
    tracker = ExperimentalFrameUsageTracker(window, probe, collector, count_acknowledged=True)
    window._displayed_page = ("first", ("p", 0, "n", (), 1, "buttons", "page"), 1)
    probe.page_sent.emit("confirmed")
    probe.connected = False
    probe.capabilities_changed.emit(frozenset())
    window._displayed_page = ("stale", ("p", 0, "n", (), 1, "buttons", "page"), 1)
    probe.page_sent.emit("stale")
    probe.connected = True
    probe.connection_established.emit("COM-test")
    window._displayed_page = ("second", ("p", 0, "n", (), 1, "buttons", "page"), 1)
    probe.page_sent.emit("confirmed")
    window._displayed_page = ("third", ("p", 0, "n", (), 1, "buttons", "other"), 1)
    probe.page_sent.emit("confirmed")
    window._displayed_page = ("fourth", ("p", 0, "n", (), 1, "buttons", "page"), 1)
    probe.page_sent.emit("confirmed")
    tracker.close()
    collector.close()
    store = UsageStore(path)
    try:
        assert store.pages()[PageRef("p", "page")].count == 2
    finally:
        store.close()
    assert application is not None


def test_counts_only_matching_frame_and_does_not_count_prefetch(tmp_path):
    application = QApplication.instance() or QApplication([])
    path = tmp_path / "usage.sqlite"
    window, probe = Window(), Probe()
    collector = ExperimentalUsageCollector(path)
    tracker = ExperimentalFrameUsageTracker(window, probe, collector)
    errors = []
    tracker.failed.connect(errors.append)
    probe.connected = True
    probe.connection_established.emit("COM-test")
    key = ("profile", 1, "name", (), 2, "buttons", "page")
    window._displayed_page = ("transfer", key, 2)
    probe.page_sent.emit("sent")
    probe.frame_completed.emit("unknown-prefetch", 1)
    probe.frame_completed.emit("transfer", 1)
    collector.close()
    store = UsageStore(path)
    try:
        usage = store.pages()
        assert len(usage) == 1
        assert usage[PageRef("profile", "page")].count == 1
        assert not errors
    finally:
        store.close()
    assert application is not None


def test_rejected_frame_index_and_disconnected_session_are_not_counted(tmp_path):
    application = QApplication.instance() or QApplication([])
    path = tmp_path / "usage.sqlite"
    window, probe = Window(), Probe()
    collector = ExperimentalUsageCollector(path)
    tracker = ExperimentalFrameUsageTracker(window, probe, collector)
    errors = []
    tracker.failed.connect(errors.append)
    probe.connected = True
    probe.connection_established.emit("COM-test")
    window._displayed_page = ("first", ("p", 1, "n", (), 2, "buttons", "id"), 2)
    probe.page_sent.emit("sent")
    probe.frame_completed.emit("first", 2)
    window._displayed_page = ("second", ("p", 1, "n", (), 2, "buttons", "id"), 2)
    probe.page_sent.emit("sent")
    probe.connected = False
    probe.capabilities_changed.emit(frozenset())
    probe.frame_completed.emit("second", 1)
    collector.close()
    store = UsageStore(path)
    try:
        assert store.pages() == {}
        assert len(errors) == 1
    finally:
        store.close()
    assert application is not None


def test_skipped_frame_removes_pending_without_counting(tmp_path):
    application = QApplication.instance() or QApplication([])
    path = tmp_path / "usage.sqlite"
    window, probe = Window(), Probe()
    collector = ExperimentalUsageCollector(path)
    tracker = ExperimentalFrameUsageTracker(window, probe, collector)
    probe.connected = True
    probe.connection_established.emit("COM-test")
    window._displayed_page = ("first", ("p", 1, "n", (), 2, "buttons", "id"), 2)
    probe.page_sent.emit("sent")
    probe.frame_skipped.emit("first", 1, "superseded")
    assert not tracker.pending
    collector.close()
    store = UsageStore(path)
    try:
        assert store.pages() == {}
    finally:
        store.close()
    assert application is not None


def test_frame_or_skip_before_page_ack_is_correlated(tmp_path):
    application = QApplication.instance() or QApplication([])
    path = tmp_path / "usage.sqlite"
    window, probe = Window(), Probe()
    collector = ExperimentalUsageCollector(path)
    tracker = ExperimentalFrameUsageTracker(window, probe, collector)
    probe.connected = True
    probe.connection_established.emit("COM-test")
    key = ("p", 1, "n", (), 2, "buttons", "id")
    probe.frame_skipped.emit("skipped", 1, "no_invalidation")
    window._displayed_page = ("skipped", key, 2)
    probe.page_sent.emit("sent")
    probe.frame_completed.emit("early", 1)
    window._displayed_page = ("early", key, 2)
    probe.page_sent.emit("sent")
    assert not tracker.early and not tracker.pending
    collector.close()
    store = UsageStore(path)
    try:
        assert store.pages()[PageRef("p", "id")].count == 1
    finally:
        store.close()
    assert application is not None


def test_duplicate_completion_does_not_count_an_old_page_again(tmp_path):
    application = QApplication.instance() or QApplication([])
    path = tmp_path / "usage.sqlite"
    window, probe = Window(), Probe()
    collector = ExperimentalUsageCollector(path)
    tracker = ExperimentalFrameUsageTracker(window, probe, collector)
    probe.connected = True
    probe.connection_established.emit("COM-test")
    first = ("p", 0, "n", (), 2, "buttons", "first")
    second = ("p", 1, "n", (), 2, "buttons", "second")
    for transfer, key, index in (("t1", first, 0), ("t2", second, 1)):
        window._displayed_page = (transfer, key, 2)
        probe.page_sent.emit("sent")
        probe.frame_completed.emit(transfer, index)
    probe.frame_completed.emit("t1", 0)
    window._displayed_page = ("t1", first, 2)
    probe.page_sent.emit("duplicate")
    collector.close()
    store = UsageStore(path)
    try:
        assert store.pages()[PageRef("p", "first")].count == 1
        assert store.pages()[PageRef("p", "second")].count == 1
        assert not tracker.early and not tracker.pending
    finally:
        store.close()
    assert application is not None


def test_pause_waits_for_pending_frame_and_resume_starts_new_diagnostic_session(tmp_path):
    application = QApplication.instance() or QApplication([])
    path = tmp_path / "usage.sqlite"
    window, probe = Window(), Probe()
    collector = ExperimentalUsageCollector(path)
    tracker = ExperimentalFrameUsageTracker(window, probe, collector)
    errors = []
    tracker.failed.connect(errors.append)
    probe.connected = True
    probe.connection_established.emit("COM-test")
    key = ("p", 0, "n", (), 1, "buttons", "page")
    window._displayed_page = ("t1", key, 1)
    probe.page_sent.emit("sent")
    with pytest.raises(RuntimeError, match="pending"):
        tracker.pause()
    probe.frame_completed.emit("t1", 0)
    tracker.pause()
    collector.begin_session("local-session", source="local")
    probe.frame_completed.emit("t1", 0)
    probe.connection_established.emit("COM-test")
    collector.record_confirmed(PageRef("p", "local"), 1.0, 1, session_id="local-session")
    tracker.resume()
    window._displayed_page = ("t2", key, 1)
    probe.page_sent.emit("sent")
    probe.frame_completed.emit("t2", 0)
    collector.close()
    store = UsageStore(path)
    try:
        assert store.pages()[PageRef("p", "page")].count == 2
        assert store.pages()[PageRef("p", "local")].count == 1
        assert not errors
    finally:
        store.close()
    assert application is not None


def test_remote_frame_during_local_session_is_saved_after_resume(tmp_path):
    application = QApplication.instance() or QApplication([])
    path = tmp_path / "usage.sqlite"
    window, probe = Window(), Probe()
    collector = ExperimentalUsageCollector(path)
    tracker = ExperimentalFrameUsageTracker(window, probe, collector)
    errors = []
    tracker.failed.connect(errors.append)
    probe.connected = True
    probe.connection_established.emit("COM-test")
    tracker.pause()
    collector.begin_session("local-session", source="local")
    key = ("p", 0, "n", (), 1, "buttons", "page")
    window._displayed_page = ("finished-during-pause", key, 1)
    probe.page_sent.emit("sent")
    probe.frame_completed.emit("finished-during-pause", 0)
    next_key = ("p", 0, "n", (), 1, "buttons", "next-page")
    window._displayed_page = ("finished-after-pause", next_key, 1)
    probe.page_sent.emit("sent")
    tracker.resume()
    probe.frame_completed.emit("finished-after-pause", 0)
    collector.close()
    store = UsageStore(path)
    try:
        assert store.pages()[PageRef("p", "page")].count == 1
        assert store.pages()[PageRef("p", "next-page")].count == 1
        assert not errors
    finally:
        store.close()
    assert application is not None
