import pytest
import time
from collections import deque
from PySide6.QtWidgets import QApplication

from dreampad.app import FooterNavigationConfig
from dreampad.device_probe import FooterButton
from dreampad.profiles import Page
from dreampad.experimental_pin_probe import ExperimentalPinProbe
from dreampad.bitmap_boot_probe import BitmapBootProbe
from dreampad.experimental_prepared_page import prepare_page
from dreampad.local_navigation_protocol import LocalNavigationSession, Route
from dreampad.revisioned_prefetch_probe import RevisionedPrefetchProbe
from test_device_probe import FakePort


@pytest.fixture
def bitmap_probe():
    application = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = BitmapBootProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.sent_at = time.monotonic()
    probe.capabilities = frozenset({"bitmap-boot-v1", "footer-nav-v1", "footer-revision-v1"})
    yield probe, port
    probe.close()
    application.processEvents()


def test_bitmap_status_rejects_stale_session_and_checks_slot_metadata(bitmap_probe):
    probe, port = bitmap_probe
    states, errors = [], []
    probe.bitmap_state_received.connect(states.append)
    probe.bitmap_error.connect(errors.append)
    probe.request_bitmap_state()
    assert port.writes[-1] == f"DREAMPAD/1 BITMAP_STATUS {'a' * 32}\n".encode()
    probe.handle_line(f"DREAMPAD/1 BITMAP_STATE {'b' * 32} {'d' * 32} - - - - 1".encode())
    assert not states and probe._bitmap_operation is not None
    probe.handle_line(f"DREAMPAD/1 BITMAP_STATE {'a' * 32} {'d' * 32} - - - - 1".encode())
    assert states == [("d" * 32, ("-", "-", "-", "-"), True)]
    probe.request_bitmap_state()
    probe.handle_line(f"DREAMPAD/1 BITMAP_STATE {'a' * 32} {'d' * 32} {'f' * 64} - - - 1".encode())
    assert errors == ["Invalid bitmap status received from device."]


def test_bitmap_hit_binds_footer_to_confirmed_transfer_and_revision(bitmap_probe):
    probe, port = bitmap_probe
    probe.bitmap_ready = True
    events, errors = [], []
    probe.bitmap_footer_requested.connect(lambda *args: events.append(args))
    probe.bitmap_error.connect(errors.append)
    assert probe.send_bitmap_page(1, "e" * 64, "f" * 32, 2, 4)
    transfer = probe.pending_transfer[0]
    assert port.writes[-1] == (
        f"DREAMPAD/1 BITMAP_SHOW {'a' * 32} {transfer} 1 {'e' * 64} 2 4\n".encode()
    )
    probe.handle_line(f"DREAMPAD/1 PAGE_HIT {'a' * 32} {transfer}".encode())
    probe.handle_line(f"DREAMPAD/1 PAGE_OK {'a' * 32} {transfer} 2".encode())
    probe.handle_line(f"DREAMPAD/1 FOOTER_PRESS_V2 {'a' * 32} {transfer} {'d' * 32} 0".encode())
    assert not events and errors == ["Cached footer revision does not match the displayed bitmap."]
    probe.handle_line(f"DREAMPAD/1 FOOTER_PRESS_V2 {'a' * 32} {transfer} {'f' * 32} 1".encode())
    assert events == [(transfer, "f" * 32, 1)]


def test_bitmap_navigation_waits_for_ping_and_settings_before_dispatch(bitmap_probe):
    probe, _ = bitmap_probe
    probe.capabilities |= {"page-nav-v1"}
    probe.pending = "b" * 32
    probe.pending_header_clock_size = ("b" * 32, 1, 0)
    events = []
    probe.page_requested.connect(lambda *args: events.append(args))
    probe.handle_line(f"DREAMPAD/1 PAGE_REQUEST {'a' * 32} {'d' * 32} 2".encode())
    assert events == []
    probe.pending = None
    probe.awaiting_footer_state = ("b" * 32, time.monotonic() + 3)
    probe._bitmap_flush_page()
    assert events == []
    probe.awaiting_footer_state = None
    probe.pending_header_clock_size = None
    probe._bitmap_flush_page()
    assert events == [("d" * 32, 2)]


def test_bitmap_navigation_during_ping_survives_nonce_change(bitmap_probe):
    probe, _ = bitmap_probe
    probe.capabilities |= {"page-nav-v1", "footer-state-v1"}
    probe.pending = "b" * 32
    events = []
    probe.page_requested.connect(lambda *args: events.append(args))
    probe.handle_line(f"DREAMPAD/1 PAGE_REQUEST {'a' * 32} {'d' * 32} 2".encode())
    probe.handle_line(f"DREAMPAD/1 PONG {'b' * 32}".encode())
    assert not events
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {'b' * 32} -".encode())
    assert events == [("d" * 32, 2)]


@pytest.fixture
def ready(monkeypatch):
    application = QApplication.instance() or QApplication([])
    monkeypatch.setattr(RevisionedPrefetchProbe, "prefetch_ready", lambda _self: True)
    port = FakePort()
    port.opened = True
    probe = ExperimentalPinProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"cache-pin-v1"})
    probe.displayed_cache_binding = ("c" * 32, "0" * 64)
    yield probe, port
    probe.close()
    application.processEvents()


def acknowledge(probe, command, sequence):
    transaction = probe._pin_transaction
    assert transaction is not None
    probe.handle_line(
        b"DREAMPAD/1 CACHE_PIN_" + command + b" " + transaction.nonce + b" " +
        transaction.transfer + b" " + str(sequence).encode()
    )


def test_local_navigation_frames_require_capability_and_current_nonce(ready):
    probe, _ = ready
    events, errors = [], []
    probe.local_cache_page.connect(events.append)
    probe.local_cache_error.connect(errors.append)
    line = (f"DREAMPAD/1 LOCAL_CACHE_PAGE {'a' * 32} {'b' * 32} 1 {'c' * 32} {'d' * 64} "
            f"next - {'e' * 64} {'b' * 16}0000000000000001").encode()
    probe.handle_line(line)
    assert not events and errors
    probe.capabilities |= {"local-cache-nav-v1"}
    probe.handle_line(line.replace(b"a" * 32, b"f" * 32, 1))
    assert not events
    probe.handle_line(line + b" unexpected")
    assert len(errors) == 2 and "Invalid local navigation event" in errors[-1]
    probe.handle_line(line)
    assert events == [line]


def test_local_navigation_ack_requires_confirmed_event_and_reports_write_failure(ready):
    probe, port = ready
    probe.capabilities |= {"local-cache-nav-v1"}
    session = LocalNavigationSession("b" * 32, "c" * 32, "d" * 64)
    session.publish((Route("next", "-", "e" * 64),))
    line = (f"DREAMPAD/1 LOCAL_CACHE_PAGE {'a' * 32} {'b' * 32} 1 {'c' * 32} {'d' * 64} "
            f"next - {'e' * 64} {'b' * 16}0000000000000001").encode()
    _, event = session.receive(line, probe.session_nonce)
    with pytest.raises(ValueError, match="unconfirmed"):
        probe.acknowledge_local_cache(session, event)
    assert not port.writes
    session.confirm(event)
    probe.acknowledge_local_cache(session, event)
    assert port.writes[-1].startswith(b"DREAMPAD/1 LOCAL_CACHE_ACK ")
    port.write_fails = True
    with pytest.raises(OSError, match="Cannot acknowledge"):
        probe.acknowledge_local_cache(session, event)
    assert not probe.connected and not port.isOpen()


def test_local_navigation_rejection_requires_rejected_event_and_reports_write_failure(ready):
    probe, port = ready
    probe.capabilities |= {"local-cache-nav-v1"}
    session = LocalNavigationSession("b" * 32, "c" * 32, "d" * 64)
    session.publish((Route("next", "-", "e" * 64),))
    line = (f"DREAMPAD/1 LOCAL_CACHE_PAGE {'a' * 32} {'b' * 32} 1 {'c' * 32} {'d' * 64} "
            f"next - {'e' * 64} {'b' * 16}0000000000000001").encode()
    _, event = session.receive(line, probe.session_nonce)
    with pytest.raises(ValueError):
        probe.reject_local_cache(session, event)
    assert not port.writes
    session.reject(event)
    replies = []
    probe.local_cache_reject_reply.connect(replies.append)
    probe.reject_local_cache(session, event)
    assert port.writes[-1] == (
        f"DREAMPAD/1 LOCAL_CACHE_REJECT {'a' * 32} {'b' * 32} 1 {'b' * 16}0000000000000001\n".encode()
    )
    line = f"DREAMPAD/1 LOCAL_CACHE_REJECT_OK {'a' * 32} {'b' * 32} 1 {'b' * 16}0000000000000001".encode()
    probe.handle_line(line.replace(b"a" * 32, b"f" * 32, 1))
    assert not replies
    probe.handle_line(line)
    assert replies == [line]
    port.write_fails = True
    with pytest.raises(OSError, match="Cannot reject"):
        probe.reject_local_cache(session, event)
    assert not probe.connected and not port.isOpen()


def test_local_navigation_resync_requires_rejected_event_and_confirmed_page(ready):
    probe, port = ready
    probe.capabilities |= {"local-cache-nav-v1"}
    session = LocalNavigationSession("b" * 32, "c" * 32, "d" * 64)
    session.publish((Route("next", "-", "e" * 64),))
    line = (f"DREAMPAD/1 LOCAL_CACHE_PAGE {'a' * 32} {'b' * 32} 1 {'c' * 32} {'d' * 64} "
            f"next - {'e' * 64} {'b' * 16}0000000000000001").encode()
    _, event = session.receive(line, probe.session_nonce)
    session.reject(event)
    with pytest.raises(ValueError):
        probe.acknowledge_local_resync(session, event, "1" * 32, "2" * 64)
    probe.displayed_cache_binding = ("1" * 32, "2" * 64)
    replies = []
    probe.local_cache_resync_ok.connect(replies.append)
    probe.acknowledge_local_resync(session, event, "1" * 32, "2" * 64)
    assert port.writes[-1] == (
        f"DREAMPAD/1 LOCAL_CACHE_RESYNC_ACK {'a' * 32} {'b' * 32} 1 {'1' * 32} {'2' * 64}\n".encode()
    )
    reply = (f"DREAMPAD/1 LOCAL_CACHE_RESYNC_OK {'a' * 32} {'b' * 32} 1 "
             f"{'1' * 32} {'2' * 64}").encode()
    probe.handle_line(reply.replace(b"a" * 32, b"f" * 32, 1))
    assert not replies
    probe.handle_line(reply)
    assert replies == [reply]
    port.write_fails = True
    with pytest.raises(OSError, match="Cannot acknowledge"):
        probe.acknowledge_local_resync(session, event, "1" * 32, "2" * 64)
    assert not probe.connected and not port.isOpen()


def test_local_navigation_disarm_reports_busy_and_handles_write_error(ready):
    probe, port = ready
    probe.capabilities |= {"local-cache-nav-v1"}
    session = LocalNavigationSession("b" * 32, "c" * 32, "d" * 64)
    replies = []
    probe.local_cache_disarm_reply.connect(replies.append)
    probe.disarm_local_cache(session)
    assert port.writes[-1] == f"DREAMPAD/1 LOCAL_CACHE_DISARM {'a' * 32} {'b' * 32}\n".encode()
    busy = f"DREAMPAD/1 LOCAL_CACHE_DISARM_BUSY {'a' * 32} {'b' * 32}".encode()
    probe.handle_line(busy.replace(b"a" * 32, b"f" * 32, 1))
    assert not replies
    probe.handle_line(busy)
    assert replies == [busy] and not session.disarm_reply(replies[0], probe.session_nonce)
    port.write_fails = True
    with pytest.raises(OSError, match="Cannot disarm"):
        probe.disarm_local_cache(session)
    assert not probe.connected and not port.isOpen()


def test_local_navigation_arm_requires_confirmed_binding(ready):
    probe, port = ready
    probe.capabilities |= {"local-cache-nav-v1"}
    session = LocalNavigationSession("b" * 32, "c" * 32, "d" * 64)
    with pytest.raises(ValueError):
        probe.arm_local_cache(session)
    probe.displayed_cache_binding = ("c" * 32, "d" * 64)
    probe.pending_transfer = ("e" * 32, 1)
    with pytest.raises(RuntimeError, match="busy"):
        probe.arm_local_cache(session)
    probe.pending_transfer = None
    replies = []
    probe.local_cache_arm_reply.connect(replies.append)
    probe.arm_local_cache(session)
    assert port.writes[-1] == (
        f"DREAMPAD/1 LOCAL_CACHE_ARM {'a' * 32} {'b' * 32} {'c' * 32} {'d' * 64}\n".encode()
    )
    line = f"DREAMPAD/1 LOCAL_CACHE_ARM_OK {'a' * 32} {'b' * 32}".encode()
    probe.handle_line(line.replace(b"a" * 32, b"f" * 32, 1))
    assert not replies
    probe.handle_line(line)
    assert replies == [line]


def test_pin_update_waits_for_each_ack_and_suspends_ping(ready):
    probe, port = ready
    finished = []
    probe.pin_finished.connect(finished.append)
    probe.begin_pin_update("c" * 32, ["0" * 64, "f" * 64])
    assert probe.pin_active and b"CACHE_PIN_BEGIN" in port.writes[-1]
    probe.poll()
    assert len(port.writes) == 1
    acknowledge(probe, b"NEXT", 0)
    assert b"CACHE_PIN_KEY" in port.writes[-1]
    acknowledge(probe, b"NEXT", 1)
    acknowledge(probe, b"NEXT", 2)
    assert b"CACHE_PIN_COMMIT" in port.writes[-1]
    acknowledge(probe, b"OK", 2)
    assert not probe.pin_active and finished == [False]


def test_extended_route_is_only_sent_with_negotiated_capability(ready):
    probe, _ = ready
    routes = (("tile19", "-", "0" * 64),)
    with pytest.raises(RuntimeError):
        probe.begin_pin_update("c" * 32, ["0" * 64], routes)
    probe.capabilities |= {"cache-routes-v1"}
    probe.begin_pin_update("c" * 32, ["0" * 64], routes)
    assert any(b" tile19 - " in frame for frame in probe._pin_transaction.frames)


def test_extended_route_pinning_yields_to_valid_user_actions(ready):
    probe, _ = ready
    probe.capabilities |= {"cache-routes-v1", "tile-press-v1"}
    events = []
    probe.tile_pressed.connect(lambda *args: events.append(args))
    probe.begin_pin_update("c" * 32, ["0" * 64], ())
    probe.handle_line(f"DREAMPAD/1 TILE_PRESS {'b' * 32} {'c' * 32} 1".encode())
    assert probe.pin_active and not events
    probe.handle_line(f"DREAMPAD/1 TILE_PRESS {'a' * 32} {'c' * 32} 1".encode())
    assert not probe.pin_active and events == [("c" * 32, 1)]


def test_pin_ack_refreshes_capabilities_only_for_current_transaction(ready, monkeypatch):
    probe, _ = ready
    clock = [10.0]
    monkeypatch.setattr("dreampad.device_probe.time.monotonic", lambda: clock[0])
    probe.capabilities_at = 5.0
    probe.begin_pin_update("c" * 32, ["0" * 64])
    probe.handle_line(f"DREAMPAD/1 CACHE_PIN_NEXT {'a' * 32} {'f' * 32} 0".encode())
    assert probe.capabilities_at == 5.0
    acknowledge(probe, b"NEXT", 0)
    assert probe.capabilities_at == 10.0
    clock[0] = 12.0
    acknowledge(probe, b"NEXT", 1)
    acknowledge(probe, b"OK", 1)
    assert probe.capabilities_at == 12.0
    probe.poll()
    assert "cache-pin-v1" in probe.capabilities


def test_foreground_page_cancels_pin_transaction(ready):
    probe, _ = ready
    finished = []
    probe.pin_finished.connect(finished.append)
    probe.begin_pin_update("c" * 32, ["0" * 64])
    probe.send_page(Page("Page", (None,) * 20), 0, 1, ())
    assert not probe.pin_active and finished == [True]


def test_timeout_and_unsupported_device_report_errors(ready):
    probe, port = ready
    errors = []
    probe.pin_failed.connect(errors.append)
    probe.capabilities = frozenset()
    with pytest.raises(RuntimeError, match="unsupported"):
        probe.begin_pin_update("c" * 32, ["0" * 64])
    assert port.writes == []
    probe.capabilities = frozenset({"cache-pin-v1"})
    probe.begin_pin_update("c" * 32, ["0" * 64])
    probe._pin_timeout()
    assert not probe.pin_active and errors == ["Device did not acknowledge the cache pin transaction"]


def test_serial_write_failure_closes_connection_and_reports_error(ready):
    probe, port = ready
    errors = []
    probe.pin_failed.connect(errors.append)
    port.write_fails = True
    probe.begin_pin_update("c" * 32, ["0" * 64])
    assert not probe.pin_active and not probe.connected and not port.isOpen()
    assert errors == ["Cannot send cache pins: test error"]


def test_displayed_cache_binding_is_recorded_only_after_page_confirmation(ready):
    probe, port = ready
    transfer = "b" * 32
    probe.capabilities = frozenset({"cache-pin-v1", "page-cache-v1"})
    probe.pending_transfer = (transfer, 0)
    probe.pending_frames = deque([b"DREAMPAD/1 PAGE_BEGIN nonce transfer 0\n"])
    probe.flow_control = True
    probe.cache_icons = True
    probe.displayed_cache_binding = None
    probe.start_page_frames()
    key = port.writes[-1].split()[-1].decode()
    assert probe.displayed_cache_binding is None
    probe.handle_line(f"DREAMPAD/1 PAGE_HIT {'a' * 32} {transfer}".encode())
    probe.handle_line(f"DREAMPAD/1 PAGE_OK {'a' * 32} {transfer} 0".encode())
    assert probe.displayed_cache_binding == (transfer, key)


def test_prepared_navigation_page_skips_page_reencoding(ready, tmp_path, monkeypatch):
    probe, port = ready
    page = Page("Neighbour", (None,) * 20)
    capabilities = {
        "cache-pin-v1", "page-v1", "grid-20-v1", "page-flow-v1",
        "icon-bulk-v1", "icon-cache-v2", "page-cache-v1",
    }
    probe.capabilities = frozenset(capabilities)
    probe.icon_base = tmp_path
    prepared = prepare_page(
        page, 1, 2, (), icon_base=tmp_path, fast_icons=True, cache_icons=True,
        fast_reference=True, clock_supported=False, home=False, icon_background=None,
    )
    monkeypatch.setattr(
        "dreampad.device_probe.encode_page_frames",
        lambda *_args, **_kwargs: pytest.fail("The prepared page was encoded again"),
    )

    assert probe.send_prepared_page(page, 1, 2, (), prepared)

    assert probe.pending_transfer is not None
    transfer, page_index = probe.pending_transfer
    assert page_index == 1
    assert port.writes[-1].startswith(
        f"DREAMPAD/1 PAGE_LOAD {probe.session_nonce} {transfer} ".encode()
    )
    assert port.writes[-1].split()[-1].decode() == prepared.key
    assert list(probe.pending_frames) == prepared.bind(probe.session_nonce, transfer)


def test_pin_update_rejects_unconfirmed_display_or_missing_current_key(ready):
    probe, port = ready
    with pytest.raises(ValueError, match="confirmed displayed page"):
        probe.begin_pin_update("d" * 32, ["0" * 64])
    with pytest.raises(ValueError, match="confirmed displayed page"):
        probe.begin_pin_update("c" * 32, ["f" * 64])
    assert port.writes == []


def test_navigation_event_cancels_pin_before_dispatch(ready, monkeypatch):
    probe, _ = ready
    seen = []
    monkeypatch.setattr(RevisionedPrefetchProbe, "handle_line", lambda self, _line: seen.append(self.pin_active))
    probe.begin_pin_update("c" * 32, ["0" * 64])
    probe.handle_line(b"DREAMPAD/1 PAGE_REQUEST nonce transfer 1")
    assert seen == [False]


def test_pin_revision_keeps_increasing_after_reconnect(ready):
    probe, port = ready
    probe.begin_pin_update("c" * 32, ["0" * 64])
    probe.close()
    port.opened = True
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"cache-pin-v1"})
    probe.displayed_cache_binding = ("c" * 32, "0" * 64)
    probe.begin_pin_update("c" * 32, ["0" * 64])
    assert port.writes[-1].split()[-2] == b"2"


def test_footer_configuration_change_cancels_pin_even_before_transfer(ready, monkeypatch):
    probe, _ = ready
    monkeypatch.setattr(RevisionedPrefetchProbe, "set_footer_configuration", lambda *_args: None)
    probe.begin_pin_update("c" * 32, ["0" * 64])
    probe.set_footer_configuration(
        (FooterNavigationConfig(), FooterNavigationConfig()),
        (FooterButton(), FooterButton()),
    )
    assert not probe.pin_active
