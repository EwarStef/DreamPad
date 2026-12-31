import pytest
from PySide6.QtWidgets import QApplication

from dreampad.app import FooterNavigationConfig
from dreampad.device_probe import DeviceProbe, FooterButton
from dreampad.profiles import Button, PAGE_SIZE, Page
from dreampad.prefetch_scheduler import PrefetchPlan, PrefetchScheduler, PrefetchTarget
from dreampad.revisioned_prefetch_probe import RevisionedPrefetchProbe
from test_device_probe import FakePort
from test_revisioned_prefetch_probe import acknowledge, press


CAPABILITIES = b"footer-nav-v1 footer-state-v1 footer-revision-v1 footer-mode-v1"


@pytest.fixture
def connection():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = RevisionedPrefetchProbe(port=port)
    probe.set_footer_configuration(
        (FooterNavigationConfig(), FooterNavigationConfig()),
        (FooterButton(), FooterButton()),
    )
    yield probe, port
    probe.close()
    app.processEvents()


def heartbeat(probe, nonce):
    probe.pending = nonce
    probe.handle_line(f"DREAMPAD/1 PONG {nonce}".encode())
    probe.handle_line(b"DREAMPAD/1 CAPS " + nonce.encode() + b" " + CAPABILITIES)


def test_v2_requires_matching_mode_ack_and_footer_state(connection):
    probe, port = connection
    nonce = "a" * 32
    heartbeat(probe, nonce)
    assert f"DREAMPAD/1 FOOTER_MODE {nonce} 2\n".encode() in port.writes
    assert probe.pending_footer_transfer is None
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {nonce} -".encode())
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {'f' * 32} 2".encode())
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {nonce} 1".encode())
    assert probe.pending_footer_transfer is None
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {nonce} 2".encode())
    assert probe.footer_mode_nonce == nonce
    assert probe.pending_footer_transfer is not None


def test_heartbeat_revokes_previous_mode_and_restarts_negotiation(connection):
    probe, _ = connection
    first, second = "a" * 32, "b" * 32
    heartbeat(probe, first)
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {first} 2".encode())
    assert probe.footer_mode_nonce == first
    heartbeat(probe, second)
    assert probe.footer_mode_nonce is None
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {first} 2".encode())
    assert probe.footer_mode_nonce is None
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {second} 2".encode())
    assert probe.footer_mode_nonce == second


def test_new_session_ignores_ack_for_pending_old_session(connection):
    probe, _ = connection
    first, second = "a" * 32, "b" * 32
    heartbeat(probe, first)
    heartbeat(probe, second)
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {first} 2".encode())
    assert probe.footer_mode_nonce is None
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {second} 2".encode())
    assert probe.footer_mode_nonce == second


def test_disconnect_rejects_late_mode_ack(connection):
    probe, _ = connection
    heartbeat(probe, "a" * 32)
    probe.close()
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {'a' * 32} 2".encode())
    assert probe.footer_mode_nonce is None


def test_mode_timeout_is_reported_and_does_not_enable_v2(connection):
    probe, _ = connection
    errors = []
    probe.footer_revision_rejected.connect(errors.append)
    heartbeat(probe, "a" * 32)
    probe.footer_mode_deadline = 0
    probe.poll()
    assert probe.footer_mode_nonce is None
    assert errors == ["Device did not acknowledge the revisioned footer mode"]
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {'a' * 32} 2".encode())
    assert probe.footer_mode_nonce is None


def test_mode_write_failure_is_reported_and_closes_connection(connection):
    probe, port = connection
    errors = []
    probe.footer_revision_rejected.connect(errors.append)
    port.write_fails = True
    heartbeat(probe, "a" * 32)
    assert errors == ["Cannot negotiate revisioned footer mode: test error"]
    assert not port.isOpen()


def test_heartbeat_does_not_replace_a_pending_mode_request(connection):
    probe, port = connection
    nonce = "a" * 32
    heartbeat(probe, nonce)
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {nonce} -".encode())
    before = len(port.writes)
    probe.poll()
    assert len(port.writes) == before
    assert probe.pending is None


def test_mode_ack_after_deadline_is_rejected(connection):
    probe, _ = connection
    errors = []
    probe.footer_revision_rejected.connect(errors.append)
    heartbeat(probe, "a" * 32)
    probe.footer_mode_deadline = 0
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {'a' * 32} 2".encode())
    assert probe.footer_mode_nonce is None
    assert errors == ["Device did not acknowledge the revisioned footer mode"]


def test_existing_host_accepts_new_capabilities_and_legacy_footer_events():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    nonce, page = "a" * 32, "b" * 32
    probe.session_nonce = nonce
    probe.awaiting_capabilities = nonce
    capabilities = (
        "page-v1 page-nav-v1 page-flow-v1 tile-press-v1 icon-raw-v1 "
        "icon-bulk-v1 icon-fit-v1 clock-v1 theme-v1 home-v1 health-v1 profile-menu-v1 "
        "home-nav-v1 profile-grid-v1 grid-20-v1 page-menu-v1 page-display-v1 icon-background-v1 "
        "tile-long-v1 tile-state-v1 display-dim-v1 device-health-v1 footer-nav-v1 footer-state-v1 "
        "footer-revision-v1 footer-mode-v1 icon-cache-v1 icon-cache-v2 icon-sd-v1 "
        "page-cache-v1 page-prefetch-v1"
    )
    probe.handle_line(f"DREAMPAD/1 CAPS {nonce} {capabilities}".encode())
    assert "footer-mode-v1" in probe.capabilities
    events = []
    probe.footer_requested.connect(lambda *args: events.append(args))
    probe.handle_line(f"DREAMPAD/1 FOOTER_PRESS {nonce} {page} 1".encode())
    probe.handle_line(f"DREAMPAD/1 FOOTER_PRESS_V2 {nonce} {page} {'c' * 32} 1".encode())
    assert events == [(page, 1)]
    probe.close()
    app.processEvents()


def test_v2_press_requires_negotiation_on_each_heartbeat(connection):
    probe, _ = connection
    events = []
    probe.committed_footer_requested.connect(lambda *args: events.append(args))
    first, second = "a" * 32, "b" * 32
    heartbeat(probe, first)
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {first} -".encode())
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {first} 2".encode())
    revision = acknowledge(probe)
    press(probe, revision)
    assert len(events) == 1
    heartbeat(probe, second)
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {second} {revision}".encode())
    press(probe, revision)
    assert len(events) == 1
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {second} 2".encode())
    assert len(events) == 2
    press(probe, revision)
    assert len(events) == 3


def test_press_before_pong_waits_for_matching_state_and_mode(connection):
    probe, _ = connection
    events = []
    probe.committed_footer_requested.connect(lambda *args: events.append(args))
    first, second = "a" * 32, "b" * 32
    heartbeat(probe, first)
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {first} -".encode())
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {first} 2".encode())
    revision = acknowledge(probe)
    probe.pending = second
    press(probe, revision)
    assert not events
    heartbeat(probe, second)
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {second} 2".encode())
    assert not events
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {second} {revision}".encode())
    assert events == [("b" * 32, 0)]


def test_queued_press_is_rejected_if_footer_state_changed(connection):
    probe, _ = connection
    events, errors = [], []
    probe.committed_footer_requested.connect(lambda *args: events.append(args))
    probe.footer_revision_rejected.connect(errors.append)
    first, second = "a" * 32, "b" * 32
    heartbeat(probe, first)
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {first} -".encode())
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {first} 2".encode())
    revision = acknowledge(probe)
    heartbeat(probe, second)
    press(probe, revision)
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {second} -".encode())
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {second} 2".encode())
    assert not events
    assert "Ignored stale or uncommitted footer revision" in errors


def test_dual_format_press_is_delivered_once_after_negotiation(connection):
    probe, _ = connection
    legacy, events = [], []
    probe.footer_requested.connect(lambda *args: legacy.append(args))
    probe.committed_footer_requested.connect(lambda *args: events.append(args))
    first, second = "a" * 32, "b" * 32
    heartbeat(probe, first)
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {first} -".encode())
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {first} 2".encode())
    revision = acknowledge(probe)
    heartbeat(probe, second)
    probe.handle_line(f"DREAMPAD/1 FOOTER_PRESS {second} {'b' * 32} 0".encode())
    press(probe, revision)
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {second} 2".encode())
    assert not events and not legacy
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {second} {revision}".encode())
    assert events == [("b" * 32, 0)] and not legacy


def test_footer_negotiation_queue_is_bounded_and_reports_overflow(connection):
    probe, _ = connection
    events, errors = [], []
    probe.committed_footer_requested.connect(lambda *args: events.append(args))
    probe.footer_revision_rejected.connect(errors.append)
    first, second = "a" * 32, "b" * 32
    heartbeat(probe, first)
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {first} -".encode())
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {first} 2".encode())
    revision = acknowledge(probe)
    heartbeat(probe, second)
    for _ in range(33):
        press(probe, revision)
    assert errors == ["Footer request queue is full; request ignored"]
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {second} 2".encode())
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {second} {revision}".encode())
    assert len(events) == 32


def test_queued_press_is_cancelled_immediately_on_action_change(connection):
    probe, _ = connection
    events, errors = [], []
    probe.committed_footer_requested.connect(lambda *args: events.append(args))
    probe.footer_revision_rejected.connect(errors.append)
    nonce = "a" * 32
    heartbeat(probe, nonce)
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {nonce} -".encode())
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {nonce} 2".encode())
    revision = acknowledge(probe)
    probe.awaiting_footer_state = (nonce, 1000000000)
    press(probe, revision)
    config = (FooterNavigationConfig(target_profile_id="other", target_page_id="page"),
              FooterNavigationConfig())
    probe.set_footer_configuration(config, (FooterButton(), FooterButton()))
    assert errors == ["Queued footer requests cancelled after footer change"]
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {nonce} {revision}".encode())
    assert not events


def test_footer_state_timeout_discards_queued_press(connection):
    probe, _ = connection
    events, errors = [], []
    probe.committed_footer_requested.connect(lambda *args: events.append(args))
    probe.footer_revision_rejected.connect(errors.append)
    nonce = "a" * 32
    heartbeat(probe, nonce)
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {nonce} -".encode())
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {nonce} 2".encode())
    revision = acknowledge(probe)
    probe.capabilities_at = 10**12
    probe.awaiting_footer_state = (nonce, 0)
    press(probe, revision)
    probe.poll()
    assert not events
    assert errors == ["Ignored stale or uncommitted footer revision"]


def test_revision_capability_without_mode_is_reported_once_and_remains_disabled(connection):
    probe, port = connection
    errors = []
    probe.footer_revision_rejected.connect(errors.append)
    nonce = "a" * 32
    probe.pending = nonce
    probe.handle_line(f"DREAMPAD/1 PONG {nonce}".encode())
    capabilities = b"footer-nav-v1 footer-state-v1 footer-revision-v1"
    for _ in range(2):
        probe.awaiting_capabilities = nonce
        probe.handle_line(b"DREAMPAD/1 CAPS " + nonce.encode() + b" " + capabilities)
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {nonce} -".encode())
    assert errors == ["Device does not support safe footer mode negotiation"]
    assert probe.pending_footer_transfer is None
    assert not any(b" FOOTER_MODE " in frame for frame in port.writes)


def test_scheduler_waits_for_mode_and_footer_ack_before_prefetch(connection):
    probe, _ = connection
    nonce = "a" * 32
    probe.pending = nonce
    probe.handle_line(f"DREAMPAD/1 PONG {nonce}".encode())
    capabilities = CAPABILITIES + (
        b" page-v1 grid-20-v1 page-flow-v1 icon-bulk-v1 icon-cache-v2 page-cache-v1 page-prefetch-v1"
    )
    probe.handle_line(b"DREAMPAD/1 CAPS " + nonce.encode() + b" " + capabilities)
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {nonce} -".encode())
    page = Page("Page", ("button",) + (None,) * (PAGE_SIZE - 1))
    plan = PrefetchPlan("b" * 32, 1, (PrefetchTarget(page, 0, 1, (Button("button", "Next"),)),))
    scheduler = PrefetchScheduler(probe, lambda _: True)
    errors = []
    scheduler.failed.connect(errors.append)
    scheduler.update_plan(plan)
    scheduler._pump()
    assert not errors and not probe.prefetch_active
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {nonce} 2".encode())
    acknowledge(probe)
    scheduler._pump()
    assert probe.prefetch_active and not errors
    scheduler.update_plan(None)
