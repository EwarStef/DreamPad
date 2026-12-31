from pathlib import Path
from dataclasses import replace
import os
import re
import subprocess
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

from dreampad.adaptive_cache import PageRef, Usage, UsageStore
from dreampad.app import FooterNavigationConfig, display_page_key
from dreampad.profiles import PAGE_SIZE, Page, Profile
from dreampad.experimental_local_navigation import ExperimentalLocalNavigation
from dreampad.experimental_frame_usage_tracker import ExperimentalFrameUsageTracker
from dreampad.experimental_snapshot_controller import PublishedSnapshot, SnapshotRequest
from dreampad.experimental_snapshot_probe import ExperimentalSnapshotProbe
from dreampad.experimental_usage_collector import ExperimentalUsageCollector
from dreampad.prefetch_scheduler import PrefetchTarget
from test_device_probe import FakePort


NONCE = "c" * 32
REVISION = "b" * 32


class MeasurementProbe(ExperimentalSnapshotProbe):
    frame_completed = Signal(str, int)
    frame_skipped = Signal(str, int, str)

    def handle_line(self, line: bytes) -> None:
        completed = re.search(rb"PAGE_FRAME_DMA_COMPLETE transfer=([0-9a-f]{32}) page=([0-9]+) ", line)
        skipped = re.search(rb"PAGE_FRAME_DIAG status=([a-z_]+) transfer=([0-9a-f]{32}) page=([0-9]+)", line)
        if completed:
            self.frame_completed.emit(completed[1].decode("ascii"), int(completed[2]))
        elif skipped:
            self.frame_skipped.emit(
                skipped[2].decode("ascii"), int(skipped[3]), skipped[1].decode("ascii"),
            )
        super().handle_line(line)


class Probe(QObject):
    local_frame = Signal(bytes)
    page_sent = Signal(str)
    capabilities_changed = Signal(object)

    def __init__(self):
        super().__init__()
        self.port = self
        self.connected = True
        self.session_nonce = NONCE
        self.capabilities = frozenset({"snapshot-sync-v2", "local-page-v2"})
        self.snapshot_active = self.pin_active = self.prefetch_active = False
        self.local_control_active = False
        self.local_navigation_active = False
        self.pending = self.pending_transfer = self.pending_footer_transfer = None
        self.awaiting_footer_state = self.pending_display_brightness = self.pending_page_display = None
        self.frames = []

    def isOpen(self):
        return self.connected

    def prefetch_ready(self):
        return not self.local_control_active

    def write(self, frame):
        self.frames.append(frame)
        return len(frame)

    def errorString(self):
        return "serial error"

    def close(self):
        self.connected = False
        self.capabilities_changed.emit(frozenset())


class Collector(QObject):
    confirmed = Signal(str, object)
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.session = None
        self.records = []
        self.page_usage = {}
        self.profile_usage = {}

    def begin_session(self, session, *, source, preserve_page=False):
        assert source == "local"
        assert preserve_page
        self.session = session

    def record_confirmed(self, page, _timestamp, sequence, *, session_id):
        assert session_id == self.session
        self.records.append((page, sequence))


class Tracker:
    def __init__(self):
        self.paused = False

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False


class Window(QObject):
    def __init__(self):
        super().__init__()
        self.profiles = [Profile(
            "cad", "CAD", (), pages=(Page("First", (None,) * PAGE_SIZE, id="first"),
                                      Page("Second", (None,) * PAGE_SIZE, id="second")),
        )]
        self._displayed_page = ("a" * 32, display_page_key(self.profiles[0], 0), 2)
        self._pending_display_page = None
        self.auto_send_profile = SimpleNamespace(isChecked=lambda: False)
        self.foreground_profile = None
        self._navigation_override = None
        self.auto_usb_timer = QTimer(self)
        self.home_target = None
        self.footer_navigation = ()

    def apply_local_page(self, profile_id, page_id, index, transfer):
        assert profile_id == "cad" and self.profiles[0].pages[index].id == page_id
        self._displayed_page = (transfer, display_page_key(self.profiles[0], index), 2)


class Snapshot(QObject):
    invalidated = Signal()
    synchronized = Signal(int)

    def __init__(self, window, request):
        super().__init__()
        self.prefetch = SimpleNamespace(window=window, enabled=True)
        self.prefetch.suspended = False
        self.prefetch.suspend_for_local_navigation = self._suspend_prefetch
        self.prefetch.resume_after_local_navigation = self._resume_prefetch
        self.request = request
        self.published = PublishedSnapshot(request, REVISION, 7)
        self.enabled = True

    def _suspend_prefetch(self):
        self.prefetch.suspended = True
        return True

    def _resume_prefetch(self):
        self.prefetch.suspended = False

    def _inputs(self):
        return self.request


@pytest.fixture
def setup():
    app = QApplication.instance() or QApplication([])
    window, probe, tracker, collector = Window(), Probe(), Tracker(), Collector()
    profile = window.profiles[0]
    request = SnapshotRequest(tuple(
        (PageRef(profile.id, page.id), PrefetchTarget(page, index, 2, ()))
        for index, page in enumerate(profile.pages)
    ), (), Path.cwd(), "dark", probe.capabilities)
    snapshot = Snapshot(window, request)
    controller = ExperimentalLocalNavigation(snapshot, probe, tracker, collector)
    errors = []
    controller.failed.connect(errors.append)
    yield controller, snapshot, probe, tracker, collector, window, errors
    controller.close()
    app.processEvents()


def arm(setup):
    controller, _, probe, tracker, _, _, _ = setup
    controller.refresh()
    assert controller.state == "arming" and tracker.paused and probe.local_control_active
    frame = probe.frames[-1].decode("ascii").split()
    assert frame[:3] == ["DREAMPAD/1", "LOCAL_ARM", NONCE]
    session = frame[3]
    probe.local_frame.emit(f"DREAMPAD/1 LOCAL_ARM_OK {NONCE} {session}".encode())
    assert controller.state == "active" and not probe.local_control_active
    return session


def event(session):
    transfer = session[:16] + "0000000000000001"
    return (f"DREAMPAD/1 LOCAL_PAGE {NONCE} {session} {REVISION} 7 1 {transfer} 0 1").encode()


def test_arm_event_durable_ack_and_disarm(setup):
    controller, snapshot, probe, tracker, collector, window, errors = setup
    session = arm(setup)
    probe.local_frame.emit(event(session))
    assert collector.records == [(PageRef("cad", "second"), 1)]
    assert window._displayed_page[1][1] == 1
    assert not any(b"LOCAL_ACK" in frame for frame in probe.frames)
    collector.confirmed.emit(session, 1)
    assert probe.frames[-1] == f"DREAMPAD/1 LOCAL_ACK {NONCE} {session} 1\n".encode()
    probe.local_frame.emit(event(session))
    assert len(collector.records) == 1
    snapshot.published = None
    snapshot.invalidated.emit()
    assert controller.state == "disarming" and probe.local_control_active
    assert probe.frames[-1] == f"DREAMPAD/1 LOCAL_DISARM {NONCE} {session}\n".encode()
    probe.local_frame.emit(f"DREAMPAD/1 LOCAL_DISARM_OK {NONCE} {session}".encode())
    assert controller.state == "idle" and not tracker.paused and not errors


def test_unconfirmed_page_and_snapshot_change_close_without_ack(setup):
    controller, snapshot, probe, tracker, collector, _, errors = setup
    session = arm(setup)
    probe.local_frame.emit(event(session))
    snapshot.published = None
    snapshot.invalidated.emit()
    collector.confirmed.emit(session, 1)
    assert not probe.connected and controller.state == "idle" and not tracker.paused and errors
    assert not any(b"LOCAL_ACK" in frame for frame in probe.frames)


def test_changed_dynamic_presentation_rejects_stale_local_event(setup):
    controller, snapshot, probe, _, collector, window, _ = setup
    session = arm(setup)
    target_ref, target = snapshot.request.targets[0]
    changed = replace(target, buttons=(SimpleNamespace(name="Updated integration"),))
    snapshot.request = replace(snapshot.request, targets=((target_ref, changed), *snapshot.request.targets[1:]))
    probe.local_frame.emit(event(session))
    assert not collector.records
    assert window._displayed_page[1][1] == 0
    assert not any(b"LOCAL_ACK" in frame for frame in probe.frames)
    assert controller.state in ("disarming", "idle")


def test_disarm_busy_closes_connection(setup):
    controller, snapshot, probe, _, _, _, errors = setup
    session = arm(setup)
    snapshot.published = None
    snapshot.invalidated.emit()
    probe.local_frame.emit(f"DREAMPAD/1 LOCAL_DISARM_BUSY {NONCE} {session}".encode())
    assert not probe.connected and controller.state == "idle" and errors


def test_snapshot_change_during_arm_closes_connection(setup):
    controller, snapshot, probe, _, _, _, errors = setup
    controller.refresh()
    snapshot.published = None
    snapshot.invalidated.emit()
    assert not probe.connected and controller.state == "idle" and errors


def test_local_activation_suspends_host_prefetch_until_device_is_idle(setup):
    controller, snapshot, probe, tracker, _, _, errors = setup
    probe.prefetch_active = True
    probe.pending_transfer = ("pending-prefetch", 1)
    controller.refresh()
    assert snapshot.prefetch.suspended
    assert controller.state == "idle" and not probe.frames and not tracker.paused

    probe.prefetch_active = False
    probe.pending_transfer = None
    session = arm(setup)
    assert snapshot.prefetch.suspended
    assert not errors

    snapshot.published = None
    snapshot.invalidated.emit()
    assert controller.state == "disarming" and snapshot.prefetch.suspended
    probe.local_frame.emit(f"DREAMPAD/1 LOCAL_DISARM_OK {NONCE} {session}".encode())
    assert not snapshot.prefetch.suspended


def test_snapshot_invalidation_resumes_prefetch_while_waiting(setup):
    controller, snapshot, _, _, _, _, _ = setup
    controller.refresh()
    assert snapshot.prefetch.suspended
    snapshot.published = None
    snapshot.invalidated.emit()
    assert not snapshot.prefetch.suspended


def test_profile_excluded_from_snapshot_remains_on_host_navigation(setup):
    controller, snapshot, probe, tracker, _, _, errors = setup
    snapshot.request = replace(snapshot.request, targets=())
    snapshot.published = PublishedSnapshot(snapshot.request, REVISION, 7)
    controller.refresh()
    assert controller.state == "idle" and not probe.frames and not tracker.paused
    assert not errors


def test_published_snapshot_is_not_armed_with_missing_or_changed_capabilities(setup):
    controller, snapshot, probe, tracker, _, _, errors = setup
    capabilities = probe.capabilities
    probe.capabilities = frozenset()
    controller.refresh()
    assert controller.state == "idle" and not probe.frames and not tracker.paused
    probe.capabilities = capabilities | {"clock-v1"}
    snapshot.request = replace(snapshot.request, capabilities=probe.capabilities)
    controller.refresh()
    assert controller.state == "idle" and not probe.frames and not tracker.paused
    probe.capabilities = capabilities
    snapshot.request = snapshot.published.request
    arm(setup)
    assert not errors


def test_switch_to_excluded_profile_disarms_local_navigation(setup):
    controller, _, probe, tracker, _, window, errors = setup
    session = arm(setup)
    dynamic = Profile("dynamic", "Dynamic", (), pages=(Page("Live", (None,) * PAGE_SIZE, id="live"),))
    window.profiles.append(dynamic)
    window._displayed_page = ("d" * 32, display_page_key(dynamic, 0), 1)
    probe.page_sent.emit("Remote page displayed")
    assert controller.state == "disarming" and probe.local_control_active
    probe.local_frame.emit(f"DREAMPAD/1 LOCAL_DISARM_OK {NONCE} {session}".encode())
    frame_count = len(probe.frames)
    controller.refresh()
    assert controller.state == "idle" and not tracker.paused and not errors
    assert len(probe.frames) == frame_count


def test_auto_switch_to_excluded_profile_disarms_before_host_navigation(setup):
    controller, _, probe, tracker, _, window, errors = setup
    session = arm(setup)
    window.foreground_profile = Profile(
        "dynamic", "Dynamic", (), pages=(Page("Live", (None,) * PAGE_SIZE, id="live"),))
    window.auto_send_profile = SimpleNamespace(isChecked=lambda: True)
    controller.refresh()
    assert controller.state == "disarming" and probe.local_control_active
    probe.local_frame.emit(f"DREAMPAD/1 LOCAL_DISARM_OK {NONCE} {session}".encode())
    assert controller.state == "idle" and not tracker.paused and not errors


def test_inflight_ping_forces_safe_disconnect_on_invalidation(setup):
    controller, snapshot, probe, _, _, _, errors = setup
    arm(setup)
    probe.pending = "d" * 32
    snapshot.published = None
    snapshot.invalidated.emit()
    assert not probe.connected and controller.state == "idle" and errors


def test_wrong_control_session_is_ignored_until_timeout(setup):
    controller, _, probe, _, _, _, errors = setup
    controller.refresh()
    probe.local_frame.emit(f"DREAMPAD/1 LOCAL_ARM_OK {NONCE} {'d' * 32}".encode())
    assert controller.state == "arming" and probe.connected
    controller.control_timer.timeout.emit()
    assert not probe.connected and errors


def test_closed_controller_ignores_late_frames(setup):
    controller, snapshot, probe, _, _, _, errors = setup
    controller.close()
    probe.local_frame.emit(event("a" * 32))
    snapshot.invalidated.emit()
    probe.page_sent.emit("sent")
    assert probe.connected and not errors


def test_snapshot_verification_error_is_reported_and_disarms(setup, monkeypatch):
    controller, snapshot, probe, _, _, _, errors = setup
    session = arm(setup)

    def fail():
        raise OSError("icon unavailable")

    monkeypatch.setattr(snapshot, "_inputs", fail)
    controller.refresh()
    assert controller.state == "disarming" and "icon unavailable" in errors[-1]
    probe.local_frame.emit(f"DREAMPAD/1 LOCAL_DISARM_OK {NONCE} {session}".encode())
    assert controller.state == "idle"


def test_failure_pauses_automatic_reconnect_long_enough_for_device_session_expiry(setup):
    controller, _, probe, _, _, window, errors = setup
    window.auto_usb_timer.start(2000)
    arm(setup)
    controller._fail("connection lost")
    assert not probe.connected and not window.auto_usb_timer.isActive()
    assert controller.reconnect_timer.isActive() and controller.reconnect_timer.interval() > 15000
    controller.reconnect_timer.start(1)
    controller._fail("manual retry failed")
    assert controller.reconnect_timer.interval() > 15000
    controller.reconnect_timer.timeout.emit()
    assert window.auto_usb_timer.isActive() and errors
    window.auto_usb_timer.stop()


def test_local_ranked_plan_retries_busy_and_stops_when_disabled(setup):
    controller, snapshot, probe, _, collector, window, errors = setup
    probe.capabilities |= {"local-prefetch-v1"}
    collector.page_usage[PageRef("cad", "second")] = Usage(20, 1)
    session = arm(setup)
    assert probe.local_navigation_active
    controller.refresh()
    fields = probe.frames[-1].decode("ascii").split()
    assert fields[:7] == ["DREAMPAD/1", "LOCAL_PLAN", NONCE, session, REVISION, "7", "a" * 32]
    plan_id = fields[7]
    assert fields[8:] == ["2", "0:0", "0:1"]
    probe.local_frame.emit(f"DREAMPAD/1 LOCAL_PLAN_BUSY {NONCE} {session} {plan_id}".encode())
    controller.plan_retry_at = 0
    controller.refresh()
    fields = probe.frames[-1].decode("ascii").split()
    new_id = fields[7]
    assert new_id != plan_id
    probe.local_frame.emit(f"DREAMPAD/1 LOCAL_PLAN_OK {NONCE} {session} {plan_id}".encode())
    assert controller.plan_pending is not None
    probe.local_frame.emit(f"DREAMPAD/1 LOCAL_PLAN_OK {NONCE} {session} {new_id}".encode())
    count = len(probe.frames)
    controller.refresh()
    assert len(probe.frames) == count
    snapshot.prefetch.enabled = False
    controller.refresh()
    fields = probe.frames[-1].decode("ascii").split()
    assert fields[8:] == ["0"]
    probe.local_frame.emit(f"DREAMPAD/1 LOCAL_PLAN_OK {NONCE} {session} {fields[7]}".encode())
    assert not errors


def test_local_plan_is_ignored_after_snapshot_invalidation(setup):
    controller, snapshot, probe, _, _, _, _ = setup
    probe.capabilities |= {"local-prefetch-v1"}
    session = arm(setup)
    controller.refresh()
    plan_id = probe.frames[-1].decode("ascii").split()[7]
    snapshot.published = None
    snapshot.invalidated.emit()
    probe.local_frame.emit(f"DREAMPAD/1 LOCAL_PLAN_OK {NONCE} {session} {plan_id}".encode())
    assert controller.state == "disarming" and controller.plan_pending is None


def test_local_plan_ranks_across_profiles_with_capacity_limit(setup):
    controller, snapshot, probe, _, collector, window, _ = setup
    probe.capabilities |= {"local-prefetch-v1"}
    pages = tuple(Page(f"Office {i}", (None,) * PAGE_SIZE, id=f"p{i:02}") for i in range(13))
    office = Profile("office", "Office", (), pages=pages)
    window.profiles.append(office)
    extra = tuple((PageRef("office", page.id), PrefetchTarget(page, i, len(pages), ()))
                  for i, page in enumerate(pages))
    snapshot.request = replace(snapshot.request, targets=snapshot.request.targets + extra)
    snapshot.published = PublishedSnapshot(snapshot.request, REVISION, 7)
    collector.page_usage[PageRef("office", "p12")] = Usage(100, 1)
    arm(setup)
    controller.refresh()
    fields = probe.frames[-1].decode("ascii").split()
    assert fields[8] == "12"
    assert fields[9] == "0:0"
    assert fields[10] == "1:12"
    assert len(fields[9:]) == 12


def test_local_plan_ignores_home_and_footer_outside_snapshot(setup):
    controller, _, probe, _, _, window, errors = setup
    probe.capabilities |= {"local-prefetch-v1"}
    home = Profile("home", "Home", (), pages=(Page("Home", (None,) * PAGE_SIZE, "home", "home"),))
    window.profiles.append(home)
    window.home_target = ("home", "home")
    window.footer_navigation = (FooterNavigationConfig(target_profile_id="home", target_page_id="home"),)
    arm(setup)
    controller.refresh()
    fields = probe.frames[-1].decode("ascii").split()
    assert fields[1] == "LOCAL_PLAN"
    assert fields[8:] == ["2", "0:0", "0:1"]
    assert not errors


def test_local_plan_interoperates_with_firmware_parser(setup):
    executable = os.environ.get("DREAMPAD_LOCAL_PREFETCH_EXE")
    if not executable:
        pytest.skip("Native local prefetch parser executable was not supplied")
    controller, _, probe, _, _, _, _ = setup
    probe.capabilities |= {"local-prefetch-v1"}
    arm(setup)
    controller.refresh()
    frame = probe.frames[-1]
    fields = frame.decode("ascii").split()
    result = subprocess.run(
        [executable], input=(NONCE + "\n").encode() + frame, capture_output=True, check=True,
    )
    assert result.stdout.decode("ascii").split() == [fields[7], *fields[8:]]


def test_local_plan_limits_usage_only_reordering(setup):
    controller, snapshot, probe, _, collector, window, _ = setup
    probe.capabilities |= {"local-prefetch-v1"}
    original = window.profiles[0]
    pages = original.pages + (Page("Third", (None,) * PAGE_SIZE, id="third"),)
    profile = replace(original, pages=pages)
    window.profiles[0] = profile
    window._displayed_page = ("a" * 32, display_page_key(profile, 0), 3)
    snapshot.request = replace(snapshot.request, targets=tuple(
        (PageRef(profile.id, page.id), PrefetchTarget(page, i, 3, ()))
        for i, page in enumerate(pages)
    ))
    snapshot.published = PublishedSnapshot(snapshot.request, REVISION, 7)
    session = arm(setup)
    controller.refresh()
    fields = probe.frames[-1].decode("ascii").split()
    probe.local_frame.emit(f"DREAMPAD/1 LOCAL_PLAN_OK {NONCE} {session} {fields[7]}".encode())
    count = len(probe.frames)
    collector.page_usage[PageRef("cad", "third")] = Usage(20, time.time())
    controller.refresh()
    assert len(probe.frames) == count
    controller.last_plan_sent -= 6
    controller.refresh()
    assert len(probe.frames) == count + 1
    assert probe.frames[-1].decode("ascii").split()[9:] == ["0:0", "0:2", "0:1"]


def test_failure_does_not_enable_automatic_reconnect_if_disabled(setup):
    controller, _, _, _, _, window, _ = setup
    arm(setup)
    controller._fail("connection lost")
    assert not controller.reconnect_timer.isActive()
    assert not window.auto_usb_timer.isActive()


def test_real_probe_tracker_and_database_handoff(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window, port = Window(), FakePort()
    port.opened = True
    probe = MeasurementProbe(port=port)
    probe.connected = True
    probe.session_nonce = NONCE
    probe.capabilities = frozenset({"snapshot-sync-v2", "local-page-v2"})
    monkeypatch.setattr(MeasurementProbe, "prefetch_ready", lambda self: not self.local_control_active)
    collector = ExperimentalUsageCollector(tmp_path / "usage.sqlite")
    tracker = ExperimentalFrameUsageTracker(window, probe, collector)
    probe.connection_established.emit("COM-test")
    probe.page_sent.emit("sent")
    profile = window.profiles[0]
    request = SnapshotRequest(tuple(
        (PageRef(profile.id, page.id), PrefetchTarget(page, index, 2, ()))
        for index, page in enumerate(profile.pages)
    ), (), Path.cwd(), "dark", probe.capabilities)
    snapshot = Snapshot(window, request)
    controller = ExperimentalLocalNavigation(snapshot, probe, tracker, collector)
    errors = []
    controller.failed.connect(errors.append)
    controller.refresh()
    assert controller.state == "idle" and not port.writes
    probe.handle_line(b"PAGE_FRAME_DMA_COMPLETE transfer=" + b"a" * 32 + b" page=0 commit_us=1")
    controller.next_attempt = 0
    controller.refresh()
    session = port.writes[-1].decode("ascii").split()[3]
    probe.handle_line(f"DREAMPAD/1 LOCAL_ARM_OK {NONCE} {session}".encode())
    probe.handle_line(event(session))
    assert not any(b"LOCAL_ACK" in frame for frame in port.writes)
    collector._flush_records()
    collector._futures[-1][0].result(timeout=5)
    collector._collect()
    assert port.writes[-1] == f"DREAMPAD/1 LOCAL_ACK {NONCE} {session} 1\n".encode()
    snapshot.published = None
    snapshot.invalidated.emit()
    probe.handle_line(f"DREAMPAD/1 LOCAL_DISARM_OK {NONCE} {session}".encode())
    controller.close()
    collector.close()
    store = UsageStore(tmp_path / "usage.sqlite")
    try:
        assert store.pages()[PageRef("cad", "first")].count == 1
        assert store.pages()[PageRef("cad", "second")].count == 1
    finally:
        store.close()
    assert len(errors) == 1 and "pending" in errors[0]
    probe.close()
    app.processEvents()
