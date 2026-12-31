import pytest
from PySide6.QtWidgets import QApplication

from dreampad.profiles import PAGE_SIZE, Page
from dreampad.experimental_pin_probe import ExperimentalPinProbe
from dreampad.experimental_snapshot_bundle import SnapshotBundle
from dreampad.experimental_snapshot_manifest import encode_manifest
from dreampad.experimental_snapshot_probe import ExperimentalSnapshotProbe
from dreampad.experimental_snapshot_sync import snapshot_timeout_seconds
from dreampad.revisioned_prefetch_probe import RevisionedPrefetchProbe
from test_device_probe import FakePort


@pytest.fixture
def ready(monkeypatch):
    application = QApplication.instance() or QApplication([])
    monkeypatch.setattr(RevisionedPrefetchProbe, "prefetch_ready", lambda _self: True)
    port = FakePort()
    port.opened = True
    probe = ExperimentalSnapshotProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"snapshot-sync-v1"})
    yield probe, port
    probe.close()
    application.processEvents()


def acknowledge(probe, port, status, position=0, generation=0):
    fields = port.writes[-1].split()
    response = b" ".join((b"DREAMPAD/1", b"SNAP_RESULT", fields[2], fields[3],
                           status.encode(), str(position).encode(), str(generation).encode()))
    probe.handle_line(response)


def test_snapshot_advances_only_on_ack_and_suspends_ping(ready):
    probe, port = ready
    finished = []
    probe.snapshot_finished.connect(lambda generation, cancelled: finished.append((generation, cancelled)))
    probe.begin_snapshot_sync(SnapshotBundle(b"manifest", (), ()))
    assert b" SNAP_BEGIN " in port.writes[-1]
    probe.poll()
    assert len(port.writes) == 1
    acknowledge(probe, port, "READY")
    assert b" SNAP_DATA " in port.writes[-1]
    acknowledge(probe, port, "READY", len(b"manifest"))
    assert b" SNAP_FINISH " in port.writes[-1]
    acknowledge(probe, port, "PUBLISHED", generation=4)
    assert not probe.snapshot_active
    assert finished == [(4, False)]


def test_local_control_routes_frames_and_blocks_ping_and_snapshot(ready):
    probe, port = ready
    frames = []
    probe.local_frame.connect(frames.append)
    probe.local_control_active = True
    probe.poll()
    assert not port.writes and not probe.prefetch_ready()
    with pytest.raises(RuntimeError, match="unavailable"):
        probe.begin_snapshot_sync(SnapshotBundle(b"manifest", (), ()))
    frame = b"DREAMPAD/1 LOCAL_ARM_OK " + b"a" * 32 + b" " + b"b" * 32
    probe.handle_line(frame)
    assert frames == [frame]
    probe.close()
    assert not probe.local_control_active


def test_v2_starts_with_durable_journal_and_requires_its_capability(ready):
    probe, port = ready
    probe.capabilities = frozenset({"snapshot-sync-v1", "snapshot-sync-v2"})
    errors = []
    probe.snapshot_failed.connect(errors.append)
    probe.begin_snapshot_sync(SnapshotBundle(encode_manifest("b" * 32, []), (), ()))
    assert b" SNAP_PENDING " in port.writes[-1]
    acknowledge(probe, port, "CLEAR")
    assert b" SNAP_BEGIN " in port.writes[-1] and b" J " in port.writes[-1]
    probe._snapshot_capabilities_changed(frozenset({"snapshot-sync-v1"}))
    assert errors == ["Snapshot synchronization is no longer available"]
    assert not probe.connected and not port.isOpen()


def test_navigation_requests_cancel_snapshot_after_inflight_ack(ready, monkeypatch):
    probe, port = ready
    seen, finished = [], []
    monkeypatch.setattr(ExperimentalPinProbe, "handle_line", lambda self, _line: seen.append(self._snapshot_cancelled))
    probe.snapshot_finished.connect(lambda generation, cancelled: finished.append((generation, cancelled)))
    probe.begin_snapshot_sync(SnapshotBundle(b"manifest", (), ()))
    probe.handle_line(b"DREAMPAD/1 PAGE_REQUEST nonce transfer 1")
    assert seen == [True]
    acknowledge(probe, port, "READY")
    assert b" SNAP_ABORT " in port.writes[-1]
    acknowledge(probe, port, "READY")
    assert finished == [(0, True)]


def test_bad_ack_reports_and_disconnects(ready):
    probe, port = ready
    errors = []
    probe.snapshot_failed.connect(errors.append)
    probe.begin_snapshot_sync(SnapshotBundle(b"manifest", (), ()))
    probe.handle_line(b"DREAMPAD/1 SNAP_RESULT stale stale READY 0 0")
    assert errors and "stale" in errors[0]
    assert not probe.snapshot_active and not probe.connected and not port.isOpen()


def test_full_flash_reports_error_without_disconnecting(ready):
    probe, port = ready
    errors = []
    probe.snapshot_failed.connect(errors.append)
    probe.begin_snapshot_sync(SnapshotBundle(b"manifest", (), ()))
    acknowledge(probe, port, "READY")
    acknowledge(probe, port, "READY", len(b"manifest"))
    acknowledge(probe, port, "NO_SPACE")
    assert errors and "NO_SPACE" in errors[0]
    assert not probe.snapshot_active and probe.connected and port.isOpen()


def test_cancel_after_manifest_commit_reports_uncertain_publication(ready):
    probe, port = ready
    finished = []
    probe.snapshot_finished.connect(lambda generation, cancelled: finished.append((generation, cancelled)))
    probe.begin_snapshot_sync(SnapshotBundle(b"manifest", (), ()))
    acknowledge(probe, port, "READY")
    acknowledge(probe, port, "READY", len(b"manifest"))
    assert b" SNAP_FINISH " in port.writes[-1]
    probe.cancel_snapshot_sync()
    acknowledge(probe, port, "PUBLISHED", generation=3)
    assert finished == [(3, True)]


def test_snapshot_timeout_reports_error_and_disconnects(ready):
    probe, port = ready
    errors = []
    probe.snapshot_failed.connect(errors.append)
    probe.begin_snapshot_sync(SnapshotBundle(b"manifest", (), ()))
    probe._snapshot_timeout()
    assert errors == ["Device did not acknowledge the snapshot transfer"]
    assert not probe.snapshot_active and not probe.connected and not port.isOpen()


def test_snapshot_progress_counts_reused_and_acknowledged_bytes(ready):
    probe, port = ready
    progress = []
    probe.snapshot_progress.connect(progress.append)
    bundle = SnapshotBundle(b"manifest", (("1" * 64, b"existing"),), ())
    probe.begin_snapshot_sync(bundle)
    acknowledge(probe, port, "PRESENT")
    assert progress[-1].completed_objects == 1
    assert progress[-1].completed_bytes == len(b"existing")
    assert progress[-1].transferred_bytes == 0
    acknowledge(probe, port, "READY")
    acknowledge(probe, port, "READY", len(b"manifest"))
    assert progress[-1].phase == "publishing"
    assert progress[-1].completed_bytes == len(b"existingmanifest")
    assert progress[-1].transferred_bytes == len(b"manifest")
    acknowledge(probe, port, "PUBLISHED", generation=1)
    assert progress[-1].phase == "published"
    assert progress[-1].completed_objects == progress[-1].total_objects == 2
    assert progress[-1].completed_bytes == progress[-1].total_bytes
    assert not probe._snapshot_total_timer.isActive()


def test_slow_progress_is_not_limited_to_old_smoke_timeout(ready, monkeypatch):
    probe, port = ready
    clock = [0.0]
    monkeypatch.setattr("dreampad.experimental_snapshot_probe.time.monotonic", lambda: clock[0])
    data = b"x" * (160 * 70)
    bundle = SnapshotBundle(b"manifest", (("1" * 64, data),), ())
    assert snapshot_timeout_seconds(bundle, False) > 490
    probe.begin_snapshot_sync(bundle)
    acknowledge(probe, port, "MISSING")
    acknowledge(probe, port, "READY")
    for position in range(160, len(data) + 1, 160):
        clock[0] += 7
        acknowledge(probe, port, "READY", position)
        assert probe.snapshot_active
        assert probe._snapshot_timer.isActive()
    assert clock[0] > 390
    assert b" SNAP_FINISH " in port.writes[-1]
    acknowledge(probe, port, "STORED")
    acknowledge(probe, port, "READY")
    acknowledge(probe, port, "READY", len(b"manifest"))
    acknowledge(probe, port, "PUBLISHED", generation=1)
    assert not probe.snapshot_active


def test_snapshot_total_timeout_is_bounded_and_reported(ready):
    probe, port = ready
    errors = []
    probe.snapshot_failed.connect(errors.append)
    probe.begin_snapshot_sync(SnapshotBundle(b"manifest", (), ()))
    assert probe._snapshot_total_timer.interval() == 600_000
    probe._snapshot_total_timeout()
    assert errors == ["Snapshot transfer exceeded its total time limit"]
    assert not probe.snapshot_active and not port.isOpen()


def test_snapshot_keepalive_preserves_session_during_slow_flash(ready):
    probe, port = ready
    probe.begin_snapshot_sync(SnapshotBundle(b"manifest", (), ()))
    probe._snapshot_keepalive()
    assert port.writes[-1] == f"DREAMPAD/1 SNAP_KEEPALIVE {probe.session_nonce}\n".encode()
    probe.cancel_snapshot_sync()
    # The outstanding request, rather than the keepalive, is acknowledged.
    fields = port.writes[0].split()
    probe.handle_line(b" ".join((b"DREAMPAD/1", b"SNAP_RESULT", fields[2], fields[3], b"READY", b"0", b"0")))
    acknowledge(probe, port, "READY")
    assert not probe.snapshot_active and not probe._snapshot_keepalive_timer.isActive()


def test_foreground_page_waits_for_snapshot_abort_before_sending(ready, monkeypatch):
    probe, port = ready
    probe.capabilities |= {"page-v1", "grid-20-v1", "page-flow-v1"}
    started = []
    monkeypatch.setattr(ExperimentalPinProbe, "start_page_frames", lambda self: started.append(self.pending_transfer))
    probe.begin_snapshot_sync(SnapshotBundle(b"manifest", (), ()))
    probe.send_page(Page("Page", (None,) * PAGE_SIZE), 0, 1, ())
    assert probe.pending_transfer is not None and not started and len(port.writes) == 1
    acknowledge(probe, port, "READY")
    assert b" SNAP_ABORT " in port.writes[-1] and not started
    acknowledge(probe, port, "READY")
    assert len(started) == 1 and started[0] == probe.pending_transfer
