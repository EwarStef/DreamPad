from dataclasses import replace
import subprocess

import pytest
from PySide6.QtWidgets import QApplication

from dreampad.app import FooterNavigationConfig, MainWindow, display_page_key
from dreampad.experimental_pin_probe import ExperimentalPinProbe
from dreampad.footer_revision_guard import FooterRevisionGuard
from dreampad.profiles import PAGE_SIZE, Button, Page, Profile
from dreampad.revisioned_prefetch_probe import RevisionedPrefetchProbe
from test_device_probe import FakePort
from test_local_cache_interop import firmware_runner


@pytest.fixture
def local_window(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(RevisionedPrefetchProbe, "prefetch_ready", lambda _self: True)
    port = FakePort()
    window = MainWindow(
        tmp_path / "profiles.json",
        device_probe_factory=lambda parent: ExperimentalPinProbe(parent, port),
    )
    window.timer.stop()
    window.auto_usb_timer.stop()
    window.local_cache_navigation.timer.stop()
    window.auto_send_profile.setChecked(False)
    profile = Profile("p", "Profile", (), pages=(
        Page("First", (None,) * PAGE_SIZE, id="first"),
        Page("Second", (None,) * PAGE_SIZE, id="second"),
    ))
    window.profiles = [profile]
    window.refresh(0)
    probe = window.device_probe
    port.opened = True
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({
        "local-cache-nav-v1", "cache-routes-v1", "cache-pin-v1", "page-cache-v1",
        "icon-bulk-v1", "icon-cache-v2", "page-flow-v1", "page-v1", "grid-20-v1",
    })
    window.adaptive_cache_enabled = False
    window.adaptive_cache_checkbox.blockSignals(True)
    window.adaptive_cache_checkbox.setChecked(False)
    window.adaptive_cache_checkbox.blockSignals(False)
    nav = window.local_cache_navigation
    source_key = nav._page_key(profile, 0)
    target_key = nav._page_key(profile, 1)
    source = "c" * 32
    window._displayed_page = (source, display_page_key(profile, 0), 2)
    probe.displayed_cache_binding = (source, source_key)
    nav._remember(display_page_key(profile, 0), source_key)
    nav._remember(display_page_key(profile, 1), target_key)
    yield window, probe, port, profile, source_key, target_key
    window._quit_requested = True
    window.close()
    app.processEvents()


def arm_navigation(window, probe):
    nav = window.local_cache_navigation
    nav.refresh()
    assert nav.phase == "pinning"
    transaction = probe._pin_transaction
    assert transaction is not None
    count = len(transaction.frames) - 2
    for sequence in range(count + 1):
        probe.handle_line(
            b"DREAMPAD/1 CACHE_PIN_NEXT " + transaction.nonce + b" " + transaction.transfer
            + b" " + str(sequence).encode()
        )
    probe.handle_line(
        b"DREAMPAD/1 CACHE_PIN_OK " + transaction.nonce + b" " + transaction.transfer
        + b" " + str(count).encode()
    )
    assert nav.phase == "arming"
    session = nav.session
    assert session is not None
    probe.handle_line(f"DREAMPAD/1 LOCAL_CACHE_ARM_OK {probe.session_nonce} {session.session}".encode())
    assert nav.phase == "armed"
    return session


def event_frame(session, source_key, target_key, action="next", context="-"):
    transfer = session.session[:16] + "0000000000000001"
    line = (f"DREAMPAD/1 LOCAL_CACHE_PAGE {'a' * 32} {session.session} 1 {'c' * 32} "
            f"{source_key} {action} {context} {target_key} {transfer}").encode()
    return line, transfer


@pytest.mark.parametrize("stale", [False, True])
def test_local_page_menu_checks_revision_and_selection(local_window, stale):
    window, probe, port, profile, source_key, _ = local_window
    profile = replace(profile, pages=profile.pages + (Page("Third", (None,) * PAGE_SIZE, id="third"),))
    window.profiles[0] = profile
    window._displayed_page = ("c" * 32, display_page_key(profile, 0), 3)
    source_key = window.local_cache_navigation._page_key(profile, 0)
    target_key = window.local_cache_navigation._page_key(profile, 2)
    probe.displayed_cache_binding = ("c" * 32, source_key)
    window.local_cache_navigation.visited.clear()
    window.local_cache_navigation._remember(display_page_key(profile, 0), source_key)
    window.local_cache_navigation._remember(display_page_key(profile, 2), target_key)
    probe.capabilities |= {"local-cache-page-menu-v1"}
    session = arm_navigation(window, probe)
    route = session.routes["page2"]
    probe.capabilities |= {"profile-menu-v1"}
    window.on_page_list_requested("c" * 32, 0)
    assert window._page_menu_snapshot is not None
    assert window._page_menu_snapshot[1] == route.context
    if stale:
        snapshot = window._page_menu_snapshot
        window._page_menu_snapshot = (snapshot[0], "f" * 32, *snapshot[2:])
    line, transfer = event_frame(session, source_key, target_key, "page2", route.context)
    probe.handle_line(line)
    if stale:
        assert window.local_cache_navigation.phase == "rejecting"
        assert window.profiles[0].selected_page_index == 0
        assert not any(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_ACK ") for frame in port.writes)
    else:
        assert window.profiles[0].selected_page_index == 2
        assert window._displayed_page[0] == transfer
        assert window._page_menu_snapshot is None
        assert any(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_ACK ") for frame in port.writes)


def configure_extra_routes(local_window):
    window, probe, port, profile, _, _ = local_window
    button = Button("nav", "Navigate", action_type="navigate", target_profile_id="home", target_page_id="home-page")
    page = replace(profile.pages[0], slots=("nav",) + (None,) * (PAGE_SIZE - 1))
    profile = replace(profile, buttons=(button,), pages=(page, profile.pages[1]))
    home = Profile("home", "Home", (), pages=(Page("Home", (None,) * PAGE_SIZE, "home", "home-page"),))
    window.profiles = [profile, home]
    window.refresh(0)
    window.footer_navigation = (
        FooterNavigationConfig(target_profile_id="home", target_page_id="home-page"),
        FooterNavigationConfig(),
    )
    guard = FooterRevisionGuard(window.footer_navigation)
    guard.connect("session")
    guard.begin("f" * 32)
    assert guard.commit("session", "f" * 32)
    probe.footer_guard = guard
    probe.capabilities |= {"local-cache-extra-v1", "local-cache-prof-menu-v1"}
    nav = window.local_cache_navigation
    source_key, target_key = nav._page_key(profile, 0), nav._page_key(home, 0)
    window._displayed_page = ("c" * 32, display_page_key(profile, 0), 2)
    probe.displayed_cache_binding = ("c" * 32, source_key)
    nav.visited.clear()
    nav._remember(display_page_key(profile, 0), source_key)
    nav._remember(display_page_key(home, 0), target_key)
    return window, probe, port, profile, home, source_key, target_key


@pytest.mark.parametrize("action", ["home", "footer0", "tile0", "prof1"])
def test_local_extra_route_selects_visited_page_in_another_profile(local_window, action):
    window, probe, port, profile, home, source_key, target_key = configure_extra_routes(local_window)
    session = arm_navigation(window, probe)
    route = session.routes[action]
    if action.startswith("prof"):
        probe.capabilities |= {"profile-menu-v1"}
        window.on_profile_list_requested("c" * 32, 0)
        assert window._profile_menu_snapshot is not None
        assert window._profile_menu_snapshot[1] == route.context
    line, transfer = event_frame(session, source_key, target_key, action, route.context)
    probe.handle_line(line)
    assert window._displayed_page == (transfer, display_page_key(home, 0), 1)
    assert probe.displayed_cache_binding == (transfer, target_key)
    assert any(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_ACK ") for frame in port.writes)


@pytest.mark.parametrize("action", ["footer0", "prof1"])
def test_local_extra_route_rejects_stale_revision(local_window, action):
    window, probe, port, _, _, source_key, target_key = configure_extra_routes(local_window)
    session = arm_navigation(window, probe)
    route = session.routes[action]
    if action == "footer0":
        probe.footer_guard.invalidate()
    else:
        window._profile_menu_snapshot = (
            "c" * 32, "f" * 32, tuple((item.id, item.name) for item in window.profiles if item.enabled),
            0, len(window.profiles),
        )
    line, _ = event_frame(session, source_key, target_key, action, route.context)
    probe.handle_line(line)
    assert window.local_cache_navigation.phase == "rejecting"
    assert window._displayed_page[0] == "c" * 32
    assert any(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_REJECT ") for frame in port.writes)
    assert not any(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_ACK ") for frame in port.writes)


@pytest.mark.parametrize("action", ["tile0", "prof1"])
def test_local_extra_route_preserves_unsaved_profile_edits(local_window, monkeypatch, action):
    window, probe, port, _, _, source_key, target_key = configure_extra_routes(local_window)
    session = arm_navigation(window, probe)
    route = session.routes[action]
    if action == "prof1":
        window._profile_menu_snapshot = (
            "c" * 32, route.context, tuple((item.id, item.name) for item in window.profiles if item.enabled),
            0, len(window.profiles),
        )
    original = window.has_unsaved_profile_edits
    monkeypatch.setattr(window, "has_unsaved_profile_edits", lambda _profile: True)
    line, _ = event_frame(session, source_key, target_key, action, route.context)
    try:
        probe.handle_line(line)
    finally:
        monkeypatch.setattr(window, "has_unsaved_profile_edits", original)
    assert window.local_cache_navigation.phase == "rejecting"
    assert window._displayed_page[0] == "c" * 32
    assert not any(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_ACK ") for frame in port.writes)


def test_local_extra_routes_are_not_published_to_older_firmware(local_window):
    window, probe, _, _, _, _, _ = configure_extra_routes(local_window)
    probe.capabilities -= {"local-cache-extra-v1", "local-cache-prof-menu-v1"}
    window.local_cache_navigation.refresh()
    assert window.local_cache_navigation.phase == "idle"


def test_local_tile_navigation_rejects_an_open_dialog(local_window, monkeypatch):
    window, probe, port, _, _, source_key, target_key = configure_extra_routes(local_window)
    session = arm_navigation(window, probe)
    route = session.routes["tile0"]
    active_modal = QApplication.activeModalWidget
    monkeypatch.setattr(QApplication, "activeModalWidget", lambda: object())
    line, _ = event_frame(session, source_key, target_key, "tile0", route.context)
    try:
        probe.handle_line(line)
    finally:
        monkeypatch.setattr(QApplication, "activeModalWidget", active_modal)
    assert window.local_cache_navigation.phase == "rejecting"
    assert window._displayed_page[0] == "c" * 32
    assert not any(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_ACK ") for frame in port.writes)


def test_all_visited_targets_keep_routes_when_many_actions_share_pages(local_window, monkeypatch):
    window, probe, _, _, _, _ = local_window
    buttons = tuple(
        Button(f"b{i}", f"Button {i}", action_type="navigate",
               target_profile_id="p", target_page_id=f"page{i % 11 + 1}")
        for i in range(PAGE_SIZE)
    )
    pages = tuple(
        Page(f"Page {i}", tuple(button.id for button in buttons) if i == 0 else (None,) * PAGE_SIZE,
             id=f"page{i}")
        for i in range(12)
    )
    profile = Profile("p", "Profile", (), buttons=buttons, pages=pages)
    window.profiles = [profile]
    window.refresh(0)
    window.home_target = ("p", "page1")
    window.footer_navigation = (
        FooterNavigationConfig(target_profile_id="p", target_page_id="page2"),
        FooterNavigationConfig(target_profile_id="p", target_page_id="page3"),
    )
    guard = FooterRevisionGuard(window.footer_navigation)
    guard.connect("session")
    guard.begin("f" * 32)
    assert guard.commit("session", "f" * 32)
    probe.footer_guard = guard
    probe.capabilities |= {"local-cache-extra-v1", "local-cache-page-menu-v1"}
    nav = window.local_cache_navigation
    monkeypatch.setattr(nav, "_page_key", lambda _profile, index: f"{index + 1:064x}")
    window._displayed_page = ("c" * 32, display_page_key(profile, 0), len(pages))
    probe.displayed_cache_binding = ("c" * 32, nav._page_key(profile, 0))
    nav.visited.clear()
    for index in range(len(pages)):
        nav._remember(display_page_key(profile, index), nav._page_key(profile, index))
    session = arm_navigation(window, probe)
    assert set(session.routes) == (
        {"next", "home", "footer0", "footer1"}
        | {f"tile{i}" for i in range(PAGE_SIZE)} | {f"page{i}" for i in range(1, 12)}
    )


@pytest.mark.parametrize("action", ["home", "footer0", "tile0", "prof1"])
def test_local_extra_route_preserves_automatic_navigation_override(local_window, monkeypatch, action):
    window, probe, _, profile, home, source_key, target_key = configure_extra_routes(local_window)
    window.auto_send_profile.blockSignals(True)
    window.auto_send_profile.setChecked(True)
    window.auto_send_profile.blockSignals(False)
    window.foreground_profile = profile
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "source.exe")
    monkeypatch.setattr(window, "resolve_foreground_profile", lambda _executable: ("source.exe", profile))
    session = arm_navigation(window, probe)
    route = session.routes[action]
    if action == "prof1":
        window._profile_menu_snapshot = (
            "c" * 32, route.context, tuple((item.id, item.name) for item in window.profiles if item.enabled),
            0, len(window.profiles),
        )
    line, _ = event_frame(session, source_key, target_key, action, route.context)
    probe.handle_line(line)
    assert window._displayed_page[1] == display_page_key(home, 0)
    assert window._navigation_override == (home.id, profile.id)
    assert window.local_cache_navigation.deferred is None


def test_local_page_is_saved_before_ack_and_duplicate_is_not_applied_twice(local_window, caplog):
    window, probe, port, profile, source_key, target_key = local_window
    session = arm_navigation(window, probe)
    line, transfer = event_frame(session, source_key, target_key)
    probe.handle_line(line)
    assert window.profiles[0].selected_page_index == 1
    assert window._displayed_page == (transfer, display_page_key(window.profiles[0], 1), 2)
    assert probe.displayed_cache_binding == (transfer, target_key)
    assert any(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_ACK ") for frame in port.writes)
    assert window.local_cache_navigation.phase == "disarming"
    count = sum(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_ACK ") for frame in port.writes)
    with caplog.at_level("INFO", logger="dreampad.local_cache_navigation"):
        probe.handle_line(line)
    assert sum(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_ACK ") for frame in port.writes) == count + 1
    assert not any("event=local_cache_page" in record.message for record in caplog.records)
    assert window.profiles[0].selected_page_index == 1
    probe.handle_line(f"DREAMPAD/1 LOCAL_CACHE_DISARM_OK {'a' * 32} {session.session}".encode())
    assert window.local_cache_navigation.phase == "idle"


def test_local_page_log_identifies_action_and_outcome(local_window, caplog):
    window, probe, _, _, source_key, target_key = local_window
    session = arm_navigation(window, probe)
    line, transfer = event_frame(session, source_key, target_key)
    with caplog.at_level("INFO", logger="dreampad.local_cache_navigation"):
        probe.handle_line(line)
    assert any(
        "event=local_cache_page" in record.message and "outcome=accepted" in record.message
        and "action=next" in record.message and f"transfer={transfer}" in record.message
        for record in caplog.records
    )


def test_previous_uses_previously_confirmed_page(local_window):
    window, probe, port, profile, source_key, target_key = local_window
    profile = replace(profile, selected_page_index=1)
    window.profiles[0] = profile
    window._displayed_page = ("c" * 32, display_page_key(profile, 1), 2)
    probe.displayed_cache_binding = ("c" * 32, target_key)
    session = arm_navigation(window, probe)
    line, transfer = event_frame(session, target_key, source_key, action="previous")
    probe.handle_line(line)
    assert window.profiles[0].selected_page_index == 0
    assert window._displayed_page[0] == transfer
    assert any(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_ACK ") for frame in port.writes)


def test_host_page_transfer_waits_until_disarm_ack(local_window):
    app = QApplication.instance()
    window, probe, port, profile, _, _ = local_window
    session = arm_navigation(window, probe)
    port.writes.clear()
    window.send_profile_page(profile, 1)
    assert window.local_cache_navigation.phase == "disarming"
    assert probe.pending_transfer is None
    assert any(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_DISARM ") for frame in port.writes)
    probe.handle_line(f"DREAMPAD/1 LOCAL_CACHE_DISARM_BUSY {'a' * 32} {session.session}".encode())
    assert probe.pending_transfer is None
    probe.handle_line(f"DREAMPAD/1 LOCAL_CACHE_DISARM_OK {'a' * 32} {session.session}".encode())
    app.processEvents()
    assert probe.pending_transfer is not None
    assert any(frame.startswith(b"DREAMPAD/1 PAGE_LOAD ") for frame in port.writes)


def test_save_failure_rejects_local_transition_without_ack(local_window, monkeypatch, caplog):
    window, probe, port, _, source_key, target_key = local_window
    session = arm_navigation(window, probe)
    monkeypatch.setattr("dreampad.app.save", lambda *_args: (_ for _ in ()).throw(OSError("disk full")))
    port.writes.clear()
    line, _ = event_frame(session, source_key, target_key)
    with caplog.at_level("INFO", logger="dreampad.local_cache_navigation"):
        probe.handle_line(line)
    assert window.profiles[0].selected_page_index == 0
    assert window.local_cache_navigation.phase == "rejecting"
    assert any(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_REJECT ") for frame in port.writes)
    assert not any(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_ACK ") for frame in port.writes)
    assert any("event=local_cache_page outcome=rejected" in record.message for record in caplog.records)


def test_fallback_request_racing_local_event_resynchronizes_to_host_selection(local_window):
    window, probe, port, profile, source_key, target_key = local_window
    session = arm_navigation(window, probe)
    window.on_device_page_requested("c" * 32, 1)
    assert window.local_cache_navigation.phase == "disarming"
    assert window.profiles[0].selected_page_index == 1
    line, transfer = event_frame(session, source_key, target_key)
    probe.handle_line(line)
    assert window.local_cache_navigation.phase == "rejecting"
    probe.handle_line(f"DREAMPAD/1 LOCAL_CACHE_REJECT_OK {'a' * 32} {session.session} 1 {transfer}".encode())
    assert window.local_cache_navigation.phase == "resync-loading"
    assert probe.pending_transfer is not None and probe.pending_transfer[1] == 1


def test_device_routes_report_compares_firmware_with_dreamapp(local_window, monkeypatch):
    window, probe, port, _, source_key, _ = local_window
    probe.capabilities |= {"local-cache-status-v1"}
    window.update_page_send_enabled()
    assert window.show_routes_button.isEnabled()
    arm_navigation(window, probe)
    shown = []
    monkeypatch.setattr(
        "dreampad.local_cache_navigation.QMessageBox.information", lambda *args: shown.append(args[2]),
    )
    window.local_cache_navigation.request_status()
    frame = port.writes[-1].decode()
    assert frame.startswith(f"DREAMPAD/1 LOCAL_CACHE_STATUS {probe.session_nonce} ")
    request = frame.split()[-1]
    probe.handle_line(f"DREAMPAD/1 LOCAL_STATUS {probe.session_nonce} {'0' * 32} ready 9 9 0 2".encode())
    for line in (
        f"DREAMPAD/1 LOCAL_STATUS {probe.session_nonce} {request} ready 2 1 0 2",
        f"DREAMPAD/1 LOCAL_STATUS_ROUTES {probe.session_nonce} {request} 0 {source_key} 0 next,footer0",
        f"DREAMPAD/1 LOCAL_STATUS_ROUTES {probe.session_nonce} {request} 1 - 0 -",
    ):
        probe.handle_line(line.encode())

    assert len(shown) == 1
    assert "2/12" in shown[0]
    assert "Profile / First" in shown[0]
    assert "next → Profile / Second" in shown[0]
    assert "footer0" in shown[0].split("\n")[-1]
    assert window.local_cache_navigation.phase == "armed"


def test_disconnected_or_unsupported_device_never_arms(local_window):
    window, probe, port, _, _, _ = local_window
    probe.capabilities -= {"local-cache-nav-v1"}
    port.writes.clear()
    window.local_cache_navigation.refresh()
    assert window.local_cache_navigation.phase == "idle"
    assert not port.writes
    probe.capabilities |= {"local-cache-nav-v1"}
    window.adaptive_cache_enabled = True
    window.adaptive_cache_checkbox.blockSignals(True)
    window.adaptive_cache_checkbox.setChecked(True)
    window.adaptive_cache_checkbox.blockSignals(False)
    window.local_cache_navigation.next_scan = 0
    window.local_cache_navigation.refresh()
    assert window.local_cache_navigation.phase == "idle"
    assert not port.writes


def test_unvisited_neighbour_does_not_publish_route(local_window):
    window, _, port, profile, _, _ = local_window
    window.local_cache_navigation.visited.pop(display_page_key(profile, 1))
    port.writes.clear()
    window.local_cache_navigation.refresh()
    assert window.local_cache_navigation.phase == "idle"
    assert not port.writes


def test_confirmed_page_schedules_route_preparation_without_waiting_for_timer(local_window):
    window, _, port, _, _, _ = local_window
    nav = window.local_cache_navigation
    nav.next_scan = float("inf")
    port.writes.clear()
    nav._page_sent("Page confirmed")
    assert nav.phase == "idle"
    QApplication.instance().processEvents()
    assert nav.phase == "pinning"
    assert port.writes[-1].startswith(b"DREAMPAD/1 CACHE_PIN_BEGIN ")


def test_route_arm_timing_is_recorded_without_corrupting_firmware_dump(local_window):
    window, probe, _, _, _, _ = local_window
    nav = window.local_cache_navigation
    window.navigation_dump.consume("NAV_TIMING_BUFFER count=0 dropped=0")
    nav._page_sent("Page confirmed")
    session = arm_navigation(window, probe)
    line = window.firmware_timing_lines[-1]
    fields = dict(field.split("=", 1) for field in line.split()[1:])
    assert line.startswith("HOST_ROUTE_ARM ")
    assert fields["origin"] == "page_sent"
    assert fields["transfer"] == session.source_transfer
    assert all(int(fields[key]) >= 0 for key in ("wait_us", "prepare_us", "pin_us", "arm_us", "total_us"))
    assert int(fields["routes"]) == 1
    window.navigation_dump.consume("NAV_TIMING_DUMP_DONE count=0")
    assert window.navigation_dump.status == "complete"


def test_local_page_rearms_after_disarm_reply_without_timer(local_window):
    window, probe, _, _, source_key, target_key = local_window
    nav = window.local_cache_navigation
    session = arm_navigation(window, probe)
    line, _ = event_frame(session, source_key, target_key)
    probe.handle_line(line)
    nav.next_scan = float("inf")
    probe.handle_line(f"DREAMPAD/1 LOCAL_CACHE_DISARM_OK {'a' * 32} {session.session}".encode())
    QApplication.instance().processEvents()
    assert nav.phase == "pinning"


def test_routes_use_pages_confirmed_by_normal_transfers(local_window, monkeypatch):
    window, probe, _, profile, _, _ = local_window
    monkeypatch.setattr(probe, "poll", lambda: None)
    nav = window.local_cache_navigation
    nav.visited.clear()
    for index in (0, 1):
        profile = replace(profile, selected_page_index=index)
        window.profiles[0] = profile
        window.send_profile_page(profile, index)
        pending = probe.pending_transfer
        assert pending is not None
        assert probe._page_key_candidate is not None, (
            probe.deferred_page, probe.pending_footer_transfer, probe.flow_control, probe.cache_icons,
        )
        probe.handle_line(f"DREAMPAD/1 PAGE_HIT {'a' * 32} {pending[0]}".encode())
        probe.handle_line(f"DREAMPAD/1 PAGE_OK {'a' * 32} {pending[0]} {index}".encode())
        assert display_page_key(profile, index) in nav.visited, (
            probe.pending_transfer, probe.displayed_cache_binding, window._displayed_page,
            window._pending_display_page, window.page_transfer_status.text(),
        )
    session = arm_navigation(window, probe)
    assert set(session.routes) == {"previous"}


def test_arm_retry_ignores_reply_from_old_transport_nonce(local_window):
    window, probe, port, _, _, _ = local_window
    window.local_cache_navigation.refresh()
    transaction = probe._pin_transaction
    count = len(transaction.frames) - 2
    for sequence in range(count + 1):
        probe.handle_line(
            b"DREAMPAD/1 CACHE_PIN_NEXT " + transaction.nonce + b" " + transaction.transfer
            + b" " + str(sequence).encode()
        )
    probe.handle_line(
        b"DREAMPAD/1 CACHE_PIN_OK " + transaction.nonce + b" " + transaction.transfer
        + b" " + str(count).encode()
    )
    session = window.local_cache_navigation.session
    assert session is not None
    probe.session_nonce = "f" * 32
    probe.handle_line(f"DREAMPAD/1 LOCAL_CACHE_ARM_OK {'a' * 32} {session.session}".encode())
    assert window.local_cache_navigation.phase == "arming"
    window.local_cache_navigation.next_retry = 0
    window.local_cache_navigation.refresh()
    assert port.writes[-1].startswith(b"DREAMPAD/1 LOCAL_CACHE_ARM " + b"f" * 32)
    probe.handle_line(f"DREAMPAD/1 LOCAL_CACHE_ARM_OK {'f' * 32} {session.session}".encode())
    assert window.local_cache_navigation.phase == "armed"


def test_foreground_profile_change_rejects_local_event(local_window):
    window, probe, port, _, source_key, target_key = local_window
    session = arm_navigation(window, probe)
    window.auto_send_profile.blockSignals(True)
    window.auto_send_profile.setChecked(True)
    window.auto_send_profile.blockSignals(False)
    window.foreground_profile = Profile("other", "Other", ())
    window._navigation_override = None
    line, _ = event_frame(session, source_key, target_key)
    probe.handle_line(line)
    assert window.local_cache_navigation.phase == "rejecting"
    assert window.profiles[0].selected_page_index == 0
    assert any(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_REJECT ") for frame in port.writes)


def test_losing_foreground_profile_rejects_stale_local_event(local_window):
    window, probe, port, profile, source_key, target_key = local_window
    window.auto_send_profile.blockSignals(True)
    window.auto_send_profile.setChecked(True)
    window.auto_send_profile.blockSignals(False)
    window.foreground_profile = profile
    session = arm_navigation(window, probe)
    window.foreground_profile = None
    line, _ = event_frame(session, source_key, target_key)
    probe.handle_line(line)
    assert window.local_cache_navigation.phase == "rejecting"
    assert window.profiles[0].selected_page_index == 0
    assert any(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_REJECT ") for frame in port.writes)


def test_dynamic_icon_change_rejects_local_event(local_window):
    window, probe, port, _, source_key, target_key = local_window
    session = arm_navigation(window, probe)
    window._integration_icon_dirty.add(("p", "button"))
    line, _ = event_frame(session, source_key, target_key)
    probe.handle_line(line)
    assert window.local_cache_navigation.phase == "rejecting"
    assert window.profiles[0].selected_page_index == 0
    assert any(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_REJECT ") for frame in port.writes)


def test_disconnect_clears_armed_session_and_visited_pages(local_window):
    window, probe, port, _, _, _ = local_window
    arm_navigation(window, probe)
    probe.connected = False
    port.opened = False
    window.local_cache_navigation.refresh()
    assert window.local_cache_navigation.phase == "idle"
    assert window.local_cache_navigation.session is None
    assert not window.local_cache_navigation.visited


def test_pin_timeout_does_not_arm(local_window):
    window, probe, port, _, _, _ = local_window
    window.local_cache_navigation.refresh()
    assert window.local_cache_navigation.phase == "pinning"
    probe._pin_timeout()
    assert window.local_cache_navigation.phase == "idle"
    assert "did not acknowledge" in window.page_transfer_status.text()
    assert not any(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_ARM ") for frame in port.writes)


def test_local_capability_pauses_adaptive_cache_without_changing_preference(local_window):
    window, probe, _, _, _, _ = local_window

    class Runtime:
        closed = False

        def close(self):
            self.closed = True

    runtime = Runtime()
    window.adaptive_cache_runtime = runtime
    window.adaptive_cache_enabled = True
    window.adaptive_cache_checkbox.blockSignals(True)
    window.adaptive_cache_checkbox.setChecked(True)
    window.adaptive_cache_checkbox.blockSignals(False)
    window._sync_adaptive_cache_runtime()
    assert runtime.closed and window.adaptive_cache_runtime is None
    assert window.adaptive_cache_enabled
    assert not window.adaptive_cache_checkbox.isChecked()
    assert not window.adaptive_cache_checkbox.isEnabled()
    arm_navigation(window, probe)
    probe.connected = False
    window._sync_adaptive_cache_runtime()
    assert window.adaptive_cache_checkbox.isChecked()


@pytest.mark.parametrize(("source_index", "action"), [(0, "next"), (1, "previous")])
@pytest.mark.parametrize("reject", [False, True])
def test_window_exchanges_frames_with_firmware_session(
    local_window, firmware_runner, monkeypatch, source_index, action, reject,
):
    window, probe, port, profile, _, _ = local_window
    nav = window.local_cache_navigation
    source_key, target_key = "d" * 64, "e" * 64
    target_index = 1 - source_index
    profile = replace(profile, selected_page_index=source_index)
    window.profiles[0] = profile
    window._displayed_page = ("c" * 32, display_page_key(profile, source_index), 2)
    probe.displayed_cache_binding = ("c" * 32, source_key)
    nav.visited.clear()
    nav._remember(display_page_key(profile, source_index), source_key)
    nav._remember(display_page_key(profile, target_index), target_key)
    monkeypatch.setattr(nav, "_page_key", lambda _profile, index: source_key if index == source_index else target_key)
    monkeypatch.setattr(probe, "poll", lambda: None)
    with subprocess.Popen(
        [str(firmware_runner)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ) as process:
        def exchange(frame):
            process.stdin.write(frame + (b"" if frame.endswith(b"\n") else b"\n"))
            process.stdin.flush()
            return process.stdout.readline().rstrip(b"\r\n")

        nav.refresh()
        cursor = 0
        while nav.phase in ("pinning", "arming"):
            assert cursor < len(port.writes) and cursor < 10
            reply = exchange(port.writes[cursor])
            cursor += 1
            probe.handle_line(reply)
        assert nav.phase == "armed"
        if reject:
            pages = list(profile.pages)
            pages[target_index] = replace(pages[target_index], name="Changed")
            window.profiles[0] = replace(profile, pages=tuple(pages))
        line = exchange(f"TEST_CLICK {'c' * 32} {source_key} {action} - {target_key}".encode())
        probe.handle_line(line)
        if reject:
            assert window.profiles[0].selected_page_index == source_index
            assert nav.phase == "rejecting"
            probe.handle_line(exchange(port.writes[cursor]))
            assert nav.phase == "resync-loading"
            pending, binding = probe.pending_transfer, probe._page_key_candidate
            assert pending is not None and binding is not None
            assert exchange(f"TEST_PRESENT {binding[0]} {binding[1]}".encode()) == b"PRESENT_OK"
            probe.handle_line(f"DREAMPAD/1 PAGE_HIT {'a' * 32} {pending[0]}".encode())
            probe.handle_line(f"DREAMPAD/1 PAGE_OK {'a' * 32} {pending[0]} {source_index}".encode())
            assert nav.phase == "resync-ack"
            resync = next(frame for frame in reversed(port.writes) if b"LOCAL_CACHE_RESYNC_ACK" in frame)
            probe.handle_line(exchange(resync))
        else:
            assert window.profiles[0].selected_page_index == target_index
            assert nav.phase == "disarming"
            assert exchange(port.writes[cursor]) == b"ACK_OK"
            cursor += 1
            probe.handle_line(exchange(port.writes[cursor]))
        assert nav.phase == "idle"
        process.stdin.close()
        assert process.wait(timeout=10) == 0, process.stderr.read().decode(errors="replace")


@pytest.mark.parametrize("action", ["home", "footer0", "tile0", "prof1"])
def test_extra_routes_exchange_frames_with_firmware_session(local_window, firmware_runner, monkeypatch, action):
    window, probe, port, profile, home, _, _ = configure_extra_routes(local_window)
    nav = window.local_cache_navigation
    source_key, target_key = "d" * 64, "e" * 64
    probe.displayed_cache_binding = ("c" * 32, source_key)
    nav.visited.clear()
    nav._remember(display_page_key(profile, 0), source_key)
    nav._remember(display_page_key(home, 0), target_key)
    monkeypatch.setattr(nav, "_page_key", lambda item, _index: source_key if item.id == profile.id else target_key)
    monkeypatch.setattr(probe, "poll", lambda: None)
    with subprocess.Popen(
        [str(firmware_runner)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ) as process:
        def exchange(frame):
            process.stdin.write(frame + (b"" if frame.endswith(b"\n") else b"\n"))
            process.stdin.flush()
            return process.stdout.readline().rstrip(b"\r\n")

        nav.refresh()
        cursor = 0
        while nav.phase in ("pinning", "arming"):
            assert cursor < len(port.writes) and cursor < 20
            probe.handle_line(exchange(port.writes[cursor]))
            cursor += 1
        assert nav.phase == "armed" and nav.session is not None
        route = nav.session.routes[action]
        if action == "prof1":
            window._profile_menu_snapshot = (
                "c" * 32, route.context, tuple((item.id, item.name) for item in window.profiles if item.enabled),
                0, len(window.profiles),
            )
        line = exchange(f"TEST_CLICK {'c' * 32} {source_key} {action} {route.context} {target_key}".encode())
        probe.handle_line(line)
        assert window._displayed_page[1] == display_page_key(home, 0)
        assert nav.phase == "disarming"
        assert exchange(port.writes[cursor]) == b"ACK_OK"
        cursor += 1
        probe.handle_line(exchange(port.writes[cursor]))
        assert nav.phase == "idle"
        process.stdin.close()
        assert process.wait(timeout=10) == 0, process.stderr.read().decode(errors="replace")


def test_timeout_closes_connection_instead_of_assuming_success(local_window):
    window, probe, port, _, _, _ = local_window
    arm_navigation(window, probe)
    window.local_cache_navigation._start_disarm()
    window.local_cache_navigation.deadline = 0
    window.local_cache_navigation.refresh()
    assert not probe.connected and not port.isOpen()
    assert "timed out" in window.page_transfer_status.text()


def test_changed_target_is_rejected_and_resynchronization_waits_for_confirmation(local_window):
    window, probe, port, profile, source_key, target_key = local_window
    session = arm_navigation(window, probe)
    window.profiles[0] = replace(profile, pages=(profile.pages[0], replace(profile.pages[1], name="Changed")))
    line, transfer = event_frame(session, source_key, target_key)
    probe.handle_line(line)
    assert window.local_cache_navigation.phase == "rejecting"
    assert window.profiles[0].selected_page_index == 0
    assert any(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_REJECT ") for frame in port.writes)
    window.local_cache_navigation.next_retry = 0
    window.local_cache_navigation.refresh()
    assert sum(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_REJECT ") for frame in port.writes) == 2
    probe.handle_line(f"DREAMPAD/1 LOCAL_CACHE_REJECT_OK {'a' * 32} {session.session} 1 {transfer}".encode())
    assert window.local_cache_navigation.phase == "resync-loading"
    pending = probe.pending_transfer
    assert pending is not None
    probe.handle_line(f"DREAMPAD/1 PAGE_HIT {'a' * 32} {pending[0]}".encode())
    probe.handle_line(f"DREAMPAD/1 PAGE_OK {'a' * 32} {pending[0]} 0".encode())
    assert window.local_cache_navigation.phase == "resync-ack"
    binding = probe.displayed_cache_binding
    assert binding is not None
    assert (
        f"DREAMPAD/1 LOCAL_CACHE_RESYNC_ACK {'a' * 32} {session.session} 1 {binding[0]} {binding[1]}\n".encode()
    ) in port.writes
    window.local_cache_navigation.next_retry = 0
    window.local_cache_navigation.refresh()
    assert sum(frame.startswith(b"DREAMPAD/1 LOCAL_CACHE_RESYNC_ACK ") for frame in port.writes) == 2
    assert window.local_cache_navigation.phase == "resync-ack"
    probe.handle_line(
        f"DREAMPAD/1 LOCAL_CACHE_RESYNC_OK {'a' * 32} {session.session} 1 {binding[0]} {binding[1]}".encode()
    )
    assert window.local_cache_navigation.phase == "idle"
