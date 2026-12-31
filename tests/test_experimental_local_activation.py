from pathlib import Path
import os
import sqlite3
import subprocess

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from dreampad.adaptive_cache import PageRef, UsageStore
from dreampad.profiles import PAGE_SIZE, Page
from dreampad.experimental_local_activation import ExperimentalLocalActivation, activation_binding
from dreampad.experimental_snapshot_controller import SnapshotRequest
from dreampad.experimental_usage_collector import ExperimentalUsageCollector
from dreampad.experimental_frame_usage_tracker import ExperimentalFrameUsageTracker
from dreampad.prefetch_scheduler import PrefetchTarget
from test_experimental_frame_usage_tracker import Probe, Window

SESSION = "a" * 32
REVISION = "b" * 32
NONCE = "c" * 32


class Collector(QObject):
    confirmed = Signal(str, object)
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.records = []
        self.session = None

    def begin_session(self, session, *, source, preserve_page=False):
        assert source == "local"
        assert preserve_page
        self.session = session

    def record_confirmed(self, page, _timestamp, sequence, *, session_id):
        assert session_id == self.session
        self.records.append((page, sequence))


def target(profile, identifier, index, count):
    page = Page(identifier, (None,) * PAGE_SIZE, id=identifier)
    return PageRef(profile, identifier), PrefetchTarget(page, index, count, ())


@pytest.fixture
def setup():
    app = QApplication.instance() or QApplication([])
    request = SnapshotRequest((target("ż", "a", 0, 1), target("CAD", "second", 1, 2),
                               target("CAD", "first", 0, 2)), (), Path.cwd(), "dark", frozenset())
    binding = activation_binding(request, SESSION, REVISION, 7, "CAD")
    collector = Collector()
    nonce, current = [NONCE], [True]
    pages, acks, errors = [], [], []
    controller = ExperimentalLocalActivation(
        collector, lambda: nonce[0], lambda _: current[0],
        lambda page, index, transfer: pages.append((page, index, transfer)),
    )
    controller.acknowledgement.connect(acks.append)
    controller.failed.connect(errors.append)
    controller.arm(binding)
    yield controller, binding, collector, nonce, current, pages, acks, errors
    app.processEvents()


def event(nonce=NONCE, sequence=1, page=1, profile=0, revision=REVISION, generation=7, session=SESSION):
    transfer = session[:16] + f"{sequence:016x}"
    return (f"DREAMPAD/1 LOCAL_PAGE {nonce} {session} {revision} {generation} {sequence} "
            f"{transfer} {profile} {page}").encode()


def test_ack_follows_durable_confirmation_and_retries_are_deduplicated(setup):
    controller, binding, collector, _, _, pages, acks, errors = setup
    assert binding.profile_ordinal == 0 and binding.pages == ("first", "second")
    controller.accept(event())
    controller.accept(event())
    assert pages == [(PageRef("CAD", "second"), 1, "a" * 16 + "0000000000000001")]
    assert collector.records == [(PageRef("CAD", "second"), 1)] and not acks
    collector.confirmed.emit(SESSION, 1)
    assert acks == [f"DREAMPAD/1 LOCAL_ACK {NONCE} {SESSION} 1\n".encode()]
    controller.accept(event())
    assert len(acks) == 2 and len(collector.records) == 1 and not errors


def test_ping_nonce_rotation_does_not_change_activation_session(setup):
    controller, _, collector, nonce, _, pages, acks, _ = setup
    controller.accept(event())
    nonce[0] = "d" * 32
    collector.confirmed.emit(SESSION, 1)
    assert acks == [f"DREAMPAD/1 LOCAL_ACK {'d' * 32} {SESSION} 1\n".encode()]
    controller.accept(event(nonce="d" * 32, sequence=2, page=0))
    assert pages[-1][0] == PageRef("CAD", "first")


def test_old_nonce_is_ignored_and_retries_with_current_nonce_work(setup):
    controller, _, collector, nonce, _, pages, _, errors = setup
    nonce[0] = "d" * 32
    controller.accept(event())
    assert not pages and not errors and not controller.faulted
    controller.accept(event(nonce="d" * 32))
    assert len(pages) == 1 and len(collector.records) == 1


@pytest.mark.parametrize("line", [event(sequence=2), event(profile=1), event(page=2),
                                  event(revision="d" * 32), event(generation=8)])
def test_mismatched_event_fails_closed(setup, line):
    controller, _, collector, _, _, pages, acks, errors = setup
    controller.accept(line)
    assert controller.faulted and errors and not pages and not acks and not collector.records


def test_confirmation_after_snapshot_change_does_not_ack(setup):
    controller, _, collector, _, current, _, acks, errors = setup
    controller.accept(event())
    current[0] = False
    collector.confirmed.emit(SESSION, 1)
    assert not acks and controller.faulted and errors


def test_session_cannot_be_reused(setup):
    controller, binding, _, _, _, _, _, _ = setup
    controller.disarm()
    with pytest.raises(ValueError, match="reused"):
        controller.arm(binding)


def test_rearming_does_not_discard_unconfirmed_activation(setup):
    controller, binding, collector, _, _, _, acks, _ = setup
    controller.accept(event())
    replacement = activation_binding(
        SnapshotRequest((target("CAD", "first", 0, 2), target("CAD", "second", 1, 2)),
                        (), Path.cwd(), "dark", frozenset()),
        "e" * 32, REVISION, 7, "CAD",
    )
    with pytest.raises(RuntimeError, match="unconfirmed"):
        controller.arm(replacement)
    assert controller.binding == binding
    collector.confirmed.emit(SESSION, 1)
    assert len(acks) == 1


def test_stale_diagnostic_frame_cannot_disrupt_local_confirmation(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "usage.sqlite"
    window, probe = Window(), Probe()
    collector = ExperimentalUsageCollector(path)
    tracker = ExperimentalFrameUsageTracker(window, probe, collector)
    errors, acks = [], []
    tracker.failed.connect(errors.append)
    probe.connected = True
    probe.connection_established.emit("COM-test")
    key = ("CAD", 1, "name", (), 2, "buttons", "second")
    window._displayed_page = ("old-transfer", key, 2)
    probe.page_sent.emit("sent")
    request = SnapshotRequest((target("CAD", "first", 0, 2), target("CAD", "second", 1, 2)),
                              (), tmp_path, "dark", frozenset())
    controller = ExperimentalLocalActivation(collector, lambda: NONCE, lambda _: True, lambda *_: None)
    controller.acknowledgement.connect(acks.append)
    controller.arm(activation_binding(request, SESSION, REVISION, 7, "CAD"))
    probe.frame_completed.emit("old-transfer", 1)
    controller.accept(event())
    collector._flush_records()
    collector._futures[-1][0].result(timeout=5)
    collector._collect()
    assert errors and "stale session" in errors[0]
    assert len(acks) == 1 and not controller.faulted
    collector.close()
    store = UsageStore(path)
    try:
        assert store.pages()[PageRef("CAD", "second")].count == 1
    finally:
        store.close()
    app.processEvents()


def test_native_activation_event_and_ack_interoperate_across_ping(setup):
    executable = os.environ.get("DREAMPAD_ACTIVATION_PROTOCOL_EXE")
    if not executable:
        pytest.skip("Native activation protocol executable was not supplied")
    controller, _, collector, nonce, _, pages, acks, _ = setup
    expected_ack = f"DREAMPAD/1 LOCAL_ACK {'d' * 32} {SESSION} 1\n".encode()
    result = subprocess.run([executable], input=expected_ack, capture_output=True, check=True, timeout=10)
    frame, ok = result.stdout.splitlines()
    assert ok == b"OK"
    controller.accept(frame)
    nonce[0] = "d" * 32
    collector.confirmed.emit(SESSION, 1)
    assert pages[0][0] == PageRef("CAD", "second") and acks == [expected_ack]


@pytest.mark.parametrize("fail_write", [False, True])
def test_real_statistics_storage_controls_acknowledgement(tmp_path, monkeypatch, fail_write):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "usage.sqlite"
    if fail_write:
        def fail(_store, _events):
            raise sqlite3.OperationalError("disk unavailable")
        monkeypatch.setattr(UsageStore, "record", fail)
    request = SnapshotRequest((target("CAD", "first", 0, 2), target("CAD", "second", 1, 2)),
                              (), tmp_path, "dark", frozenset())
    collector = ExperimentalUsageCollector(path)
    controller = ExperimentalLocalActivation(collector, lambda: NONCE, lambda _: True,
                                             lambda *_args: None)
    acknowledgements, errors = [], []
    controller.acknowledgement.connect(acknowledgements.append)
    controller.failed.connect(errors.append)
    controller.arm(activation_binding(request, SESSION, REVISION, 7, "CAD"))
    controller.accept(event())
    assert not acknowledgements
    collector._flush_records()
    try:
        collector._futures[-1][0].result(timeout=5)
    except sqlite3.OperationalError:
        if not fail_write:
            raise
    collector._collect()
    if fail_write:
        assert not acknowledgements and controller.faulted and errors
    else:
        assert len(acknowledgements) == 1
        store = UsageStore(path)
        try:
            assert store.pages()[PageRef("CAD", "second")].count == 1
        finally:
            store.close()
    collector.close()
    app.processEvents()
