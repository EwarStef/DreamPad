from dataclasses import replace
import logging

import pytest
from PySide6.QtWidgets import QApplication

from dreampad.app import FooterNavigationConfig, MainWindow, display_page_key
from dreampad.device_probe import FooterButton
from dreampad.profiles import Button, PAGE_SIZE, Page
from dreampad.device_event_router import DeviceEventRouter
from dreampad.footer_event_dispatcher import FooterEventDispatcher
from dreampad.prefetch_scheduler import PrefetchScheduler
from dreampad.revisioned_prefetch_probe import RevisionedPrefetchProbe
from test_device_probe import FakePort
from test_revisioned_prefetch_probe import acknowledge, negotiate, press


@pytest.fixture
def setup(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: RevisionedPrefetchProbe(parent, port))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    probe = window.device_probe
    profile = window.profiles[1]
    window._displayed_page = ("b" * 32, display_page_key(profile, 0), len(profile.pages))
    port.opened = True
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({
        "footer-nav-v1", "footer-state-v1", "footer-revision-v1", "footer-mode-v1",
        "page-v1", "grid-20-v1", "page-flow-v1", "icon-bulk-v1",
        "icon-cache-v2", "page-cache-v1", "page-prefetch-v1",
    })
    button = Button("footer", "Run", shortcut="Ctrl+A")
    config = (FooterNavigationConfig(button=button), FooterNavigationConfig())
    visual = (FooterButton("Run", enabled=True), FooterButton())
    window.footer_navigation = config
    executed = []
    monkeypatch.setattr(window, "execute_device_button",
                        lambda _profile, item, *_args, **_kwargs: executed.append(item.shortcut))
    probe.set_footer_configuration(config, visual)
    negotiate(probe)
    revision = acknowledge(probe)
    scheduler = PrefetchScheduler(probe, lambda _: True)
    dispatcher = FooterEventDispatcher(probe, scheduler, window.on_footer_navigation_requested)
    page = Page("Prefetch", ("button",) + (None,) * (PAGE_SIZE - 1))
    probe.begin_prefetch(page, 0, 1, (Button("button", "Next"),))
    yield window, probe, scheduler, dispatcher, config, visual, revision, executed
    scheduler.update_plan(None)
    window.close()
    app.processEvents()


def finish_abort(probe):
    nonce, transfer = probe.session_nonce, probe.pending_transfer[0]
    probe.handle_line(f"DREAMPAD/1 PAGE_MISS {nonce} {transfer}".encode())
    assert probe.prefetch_abort_sent
    probe.handle_line(f"DREAMPAD/1 PAGE_ABORTED {nonce} {transfer}".encode())


def test_revisioned_footer_works_without_local_navigation(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    window = MainWindow(
        tmp_path / "profiles.json",
        device_probe_factory=lambda parent: RevisionedPrefetchProbe(parent, port),
    )
    window.timer.stop()
    window.auto_usb_timer.stop()
    window.auto_send_profile.setChecked(False)
    probe = window.device_probe
    profile = window.profiles[1]
    window._displayed_page = ("b" * 32, display_page_key(profile, 0), len(profile.pages))
    button = Button("footer", "Run", shortcut="Ctrl+A")
    window.footer_navigation = (FooterNavigationConfig(button=button), FooterNavigationConfig())
    executed = []
    monkeypatch.setattr(window, "execute_device_button",
                        lambda _profile, item, *_args, **_kwargs: executed.append(item.shortcut))
    port.opened = True
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({
        "footer-nav-v1", "footer-state-v1", "footer-revision-v1", "footer-mode-v1",
    })
    window.sync_footer_navigation()
    negotiate(probe)
    revision = acknowledge(probe)
    window._displayed_page = ("b" * 32, display_page_key(profile, 0), len(profile.pages))
    press(probe, revision)
    assert executed == ["Ctrl+A"]
    press(probe, "c" * 32)
    assert executed == ["Ctrl+A"]
    window.footer_navigation = (
        FooterNavigationConfig(button=replace(button, shortcut="Ctrl+B")), FooterNavigationConfig(),
    )
    window.sync_footer_navigation()
    press(probe, revision)
    assert executed == ["Ctrl+A"]
    updated = acknowledge(probe)
    press(probe, updated)
    assert executed == ["Ctrl+A", "Ctrl+B"]
    probe.close()
    window.close()
    app.processEvents()


def test_detaching_dispatcher_restores_one_direct_footer_handler(setup):
    _, probe, _, dispatcher, _, _, revision, executed = setup
    probe.cancel_prefetch()
    finish_abort(probe)
    dispatcher.detach()
    press(probe, revision)
    assert executed == ["Ctrl+A"]


def test_footer_press_waits_for_cancellation_before_executing(setup):
    _, probe, _, _, _, _, revision, executed = setup
    press(probe, revision)
    assert not executed and probe.prefetch_cancel_requested
    finish_abort(probe)
    assert executed == ["Ctrl+A"]


def test_queued_press_rechecks_action_after_cancellation(setup):
    window, probe, _, dispatcher, config, visual, revision, executed = setup
    rejected = []
    dispatcher.rejected.connect(rejected.append)
    press(probe, revision)
    updated = (replace(config[0], button=replace(config[0].button, shortcut="Ctrl+B")), config[1])
    window.footer_navigation = updated
    probe.set_footer_configuration(updated, visual)
    finish_abort(probe)
    assert not executed
    assert rejected == ["Queued footer request became stale"]
    assert probe.pending_footer_transfer is not None
    new = acknowledge(probe)
    press(probe, new)
    assert executed == ["Ctrl+B"]


def test_footer_edit_cancels_prefetch_and_resynchronizes_without_a_press(setup):
    window, probe, _, _, config, visual, _, _ = setup
    updated = (replace(config[0], button=replace(config[0].button, shortcut="Ctrl+B")), config[1])
    window.footer_navigation = updated
    probe.set_footer_configuration(updated, visual)
    assert probe.prefetch_cancel_requested
    finish_abort(probe)
    assert probe.pending_footer_transfer is not None
    acknowledge(probe)


def test_queued_press_rechecks_displayed_page(setup):
    window, probe, _, _, _, _, revision, executed = setup
    press(probe, revision)
    window._displayed_page = None
    finish_abort(probe)
    assert not executed


def test_real_app_page_request_waits_for_prefetch_cancellation(setup, monkeypatch):
    window, probe, scheduler, _, _, _, _, _ = setup
    requests = []
    monkeypatch.setattr(window, "_handle_device_page_requested",
                        lambda transfer, index, **kwargs: requests.append((transfer, index)))
    router = DeviceEventRouter(window, probe, scheduler)
    probe.capabilities |= {"page-nav-v1"}
    probe.handle_line(f"DREAMPAD/1 PAGE_REQUEST {probe.session_nonce} {'b' * 32} 2".encode())
    assert not requests and probe.prefetch_cancel_requested
    finish_abort(probe)
    assert requests == [("b" * 32, 2)]
    router.detach()


def test_device_request_is_rejected_if_nonce_changes_while_queued(setup, monkeypatch):
    window, probe, scheduler, _, _, _, _, _ = setup
    requests, rejected = [], []
    monkeypatch.setattr(window, "_handle_device_page_requested",
                        lambda transfer, index, **kwargs: requests.append((transfer, index)))
    router = DeviceEventRouter(window, probe, scheduler)
    router.rejected.connect(rejected.append)
    probe.capabilities |= {"page-nav-v1"}
    probe.handle_line(f"DREAMPAD/1 PAGE_REQUEST {probe.session_nonce} {'b' * 32} 2".encode())
    probe.session_nonce = "c" * 32
    finish_abort(probe)
    assert not requests
    assert rejected == ["Queued device request belongs to an old connection"]
    router.detach()


@pytest.mark.parametrize(("enabled", "changed", "expected"), [
    (False, False, []),
    (True, False, ["Ctrl+A"]),
    (True, True, []),
])
def test_tile_action_during_prefetch_checks_action_and_displayed_page(
    setup, monkeypatch, enabled, changed, expected,
):
    window, probe, scheduler, _, _, _, _, _ = setup
    button = Button("tile", "Run", shortcut="Ctrl+A")
    profile = replace(
        window.profiles[1], buttons=(button,),
        pages=(Page("Page", ("tile",) + (None,) * (PAGE_SIZE - 1)),),
    )
    window.profiles[1] = profile
    window._displayed_page = ("b" * 32, display_page_key(profile, 0), 1)
    window.enable_actions.setChecked(enabled)
    monkeypatch.setattr(window, "execute_device_button", MainWindow.execute_device_button.__get__(window))
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    monkeypatch.setattr("dreampad.app.match_profile", lambda *_: window.profiles[1])
    sent = []
    monkeypatch.setattr("dreampad.app.send_shortcut", sent.append)
    probe.capabilities |= {"tile-press-v1"}
    router = DeviceEventRouter(window, probe, scheduler)
    probe.handle_line(f"DREAMPAD/1 TILE_PRESS {probe.session_nonce} {'b' * 32} 0".encode())
    assert not sent and probe.prefetch_cancel_requested
    if changed:
        window.profiles[1] = replace(profile, buttons=(replace(button, shortcut="Ctrl+B"),))
    finish_abort(probe)
    assert sent == expected
    router.detach()


def test_swipe_after_prefetch_cancellation_sends_requested_page(setup):
    window, probe, scheduler, _, _, _, _, _ = setup
    profile = window.profiles[1]
    profile = replace(profile, pages=(profile.pages[0], Page("Next", (None,) * PAGE_SIZE)))
    window.profiles[1] = profile
    window._displayed_page = ("b" * 32, display_page_key(profile, 0), len(profile.pages))
    router = DeviceEventRouter(window, probe, scheduler)
    probe.capabilities |= {"page-nav-v1"}
    probe.handle_line(f"DREAMPAD/1 PAGE_REQUEST {probe.session_nonce} {'b' * 32} 1".encode())
    finish_abort(probe)
    assert probe.pending_transfer is not None and probe.pending_transfer[1] == 1
    nonce, transfer = probe.session_nonce, probe.pending_transfer[0]
    probe.handle_line(f"DREAMPAD/1 PAGE_HIT {nonce} {transfer}".encode())
    probe.handle_line(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 1".encode())
    assert window._displayed_page[0] == transfer
    assert window._displayed_page[1][:2] == (profile.id, 1)
    router.detach()


def test_navigation_diagnostics_distinguish_queued_and_stale_page_requests(setup, caplog):
    window, probe, scheduler, _, _, _, _, _ = setup
    profile = window.profiles[1]
    profile = replace(profile, pages=(profile.pages[0], Page("Next", (None,) * PAGE_SIZE)))
    window.profiles[1] = profile
    window._displayed_page = ("b" * 32, display_page_key(profile, 0), len(profile.pages))
    router = DeviceEventRouter(window, probe, scheduler)
    probe.capabilities |= {"page-nav-v1"}
    request = f"DREAMPAD/1 PAGE_REQUEST {probe.session_nonce} {'b' * 32} 1".encode()
    with caplog.at_level(logging.INFO, logger="dreampad.navigation_diagnostics"):
        probe.handle_line(request)
        probe.handle_line(request)
        finish_abort(probe)
        nonce, transfer = probe.session_nonce, probe.pending_transfer[0]
        probe.handle_line(f"DREAMPAD/1 PAGE_HIT {nonce} {transfer}".encode())
        probe.handle_line(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 1".encode())
    messages = [record.getMessage() for record in caplog.records
                if record.name == "dreampad.navigation_diagnostics"]
    assert sum("stage=frame command=PAGE_REQUEST" in message for message in messages) == 2
    assert any("stage=page_enqueue id=1" in message for message in messages)
    assert any("stage=page_enqueue id=2" in message for message in messages)
    assert any("stage=page_dispatch id=1 mode=queued" in message for message in messages)
    assert any("stage=page_dispatch id=2 mode=queued" in message for message in messages)
    assert all(probe.session_nonce not in message and "b" * 32 not in message for message in messages)
    router.detach()


def test_navigation_diagnostics_trace_footer_event_without_session_data(setup, caplog):
    _, probe, _, _, _, _, revision, executed = setup
    with caplog.at_level(logging.INFO, logger="dreampad.navigation_diagnostics"):
        press(probe, revision)
        finish_abort(probe)
    messages = [record.getMessage() for record in caplog.records
                if record.name == "dreampad.navigation_diagnostics"]
    assert any("stage=frame command=FOOTER_PRESS_V2" in message for message in messages)
    assert any("stage=footer_validation outcome=accepted" in message for message in messages)
    assert any("stage=footer_received id=1" in message and "prefetch=1" in message for message in messages)
    assert any("stage=footer_dispatch id=1 outcome=execute" in message for message in messages)
    assert executed == ["Ctrl+A"]
    assert all(probe.session_nonce not in message and revision not in message for message in messages)


def test_navigation_diagnostics_record_direct_page_request_while_transfer_pending(setup, caplog):
    window, probe, scheduler, _, _, _, _, _ = setup
    profile = window.profiles[1]
    profile = replace(profile, pages=(profile.pages[0], Page("Next", (None,) * PAGE_SIZE)))
    window.profiles[1] = profile
    window._displayed_page = ("b" * 32, display_page_key(profile, 0), len(profile.pages))
    router = DeviceEventRouter(window, probe, scheduler)
    probe.capabilities |= {"page-nav-v1"}
    request = f"DREAMPAD/1 PAGE_REQUEST {probe.session_nonce} {'b' * 32} 1".encode()
    probe.handle_line(request)
    finish_abort(probe)
    assert probe.pending_transfer is not None
    with caplog.at_level(logging.INFO, logger="dreampad.navigation_diagnostics"):
        probe.handle_line(request)
    messages = [record.getMessage() for record in caplog.records
                if record.name == "dreampad.navigation_diagnostics"]
    assert any("stage=page_dispatch id=2 mode=direct" in message for message in messages)
    router.detach()
