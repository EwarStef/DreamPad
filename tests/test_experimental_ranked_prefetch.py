from dataclasses import replace
import time

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from dreampad.adaptive_cache import PageRef, Usage
from dreampad.app import FooterNavigationConfig, MainWindow, display_page_key
from dreampad.profiles import PAGE_SIZE, Button, Page, Profile
from dreampad.experimental_pin_probe import ExperimentalPinProbe
from dreampad.experimental_prefetch_controller import ExperimentalPrefetchController
from dreampad.footer_revision_guard import Revision
from dreampad.revisioned_prefetch_probe import RevisionedPrefetchProbe
from test_device_probe import FakePort


class Collector(QObject):
    updated = Signal()

    def __init__(self):
        super().__init__()
        self.page_usage = {}
        self.profile_usage = {}


@pytest.fixture
def ranked(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: ExperimentalPinProbe(parent, port))
    monkeypatch.setattr(RevisionedPrefetchProbe, "prefetch_ready", lambda _self: True)
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_usb_timer.stop()
    probe = window.device_probe
    port.opened = True
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({
        "footer-nav-v1", "footer-state-v1", "footer-revision-v1", "footer-mode-v1",
        "page-v1", "grid-20-v1", "page-flow-v1", "icon-bulk-v1",
        "icon-cache-v2", "page-cache-v1", "page-prefetch-v1", "cache-pin-v1",
        "page-prepare-v1",
        "home-v1", "health-v1", "profile-menu-v1",
    })
    slots = (None,) * PAGE_SIZE
    home = Profile("home", "Home", (), pages=(
        Page("Home", slots, "home", "home-page"),
        Page("Health", slots, "health", "health"),
        Page("Work", slots, id="home-work"),
    ))
    work = Profile("work", "Work", (), pages=(
        Page("Current", slots, id="current"),
        Page("Neighbour", slots, id="neighbour"),
    ))
    popular = Profile("popular", "Popular", (), pages=(Page("Popular", slots, id="popular-page"),))
    window.profiles = [home, work, popular]
    window.home_target = None
    window._displayed_page = ("c" * 32, display_page_key(work, 0), len(work.pages))
    probe.displayed_cache_binding = ("c" * 32, "0" * 64)
    collector = Collector()
    collector.page_usage[PageRef("popular", "popular-page")] = Usage(20, time.time())
    controller = ExperimentalPrefetchController(window, probe)
    probe.pending_footer_transfer = None
    probe.awaiting_footer_state = None
    controller.enable_usage_ranking(collector)
    controller.set_enabled(True)
    yield window, probe, controller, collector, port
    controller.set_enabled(False)
    controller.ranked.close()
    window._quit_requested = True
    window.close()
    app.processEvents()


def finish_preparation(controller):
    assert controller.ranked.job is not None
    controller.ranked.job.result(timeout=10)
    controller.refresh()


def finish_pins(probe):
    while probe.pin_active:
        transaction = probe._pin_transaction
        command = b"OK" if transaction._position == len(transaction.frames) - 1 else b"NEXT"
        sequence = len(transaction.frames) - 2 if command == b"OK" else transaction._position
        probe.handle_line(b"DREAMPAD/1 CACHE_PIN_" + command + b" " + transaction.nonce + b" " +
                          transaction.transfer + b" " + str(sequence).encode())


def test_ranked_pages_are_prepared_then_pinned_before_prefetch(ranked, monkeypatch):
    _, probe, controller, _, port = ranked
    assert controller.scheduler.plan is None
    finish_preparation(controller)
    assert probe.pin_active and b"CACHE_PIN_BEGIN" in port.writes[-1]
    assert len(probe._pin_transaction.frames[0].split()) == 9
    assert any(b"CACHE_PIN_ROUTE" in frame and b" next " in frame
               for frame in probe._pin_transaction.frames)
    assert controller.scheduler.plan is None
    finish_pins(probe)
    controller.refresh()
    assert [target.page.id for target in controller.scheduler.plan.targets] == [
        "home-page", "neighbour", "home-work", "popular-page", "health",
    ]
    prepared = controller.scheduler.plan.targets[0].prepared
    assert prepared is not None
    monkeypatch.setattr(
        "dreampad.device_probe.encode_page_frames",
        staticmethod(lambda *_args, **_kwargs: pytest.fail("The page was rendered again")),
    )
    controller.scheduler._pump()
    assert probe.prefetch_active and probe.pending_transfer[1] == 0
    assert port.writes[-1].split()[-1].decode() == prepared.key
    transfer = probe.pending_transfer[0]
    probe.handle_line(f"DREAMPAD/1 PAGE_MISS {probe.session_nonce} {transfer}".encode())
    assert port.writes[-1] == prepared.bind(probe.session_nonce, transfer)[0]


def test_extended_routes_are_negotiated_and_pinned(ranked):
    window, probe, controller, _, _ = ranked
    work = window.profiles[1]
    button = Button("nav", "Navigate", action_type="navigate",
                    target_profile_id="popular", target_page_id="popular-page")
    page = replace(work.pages[0], slots=("nav",) + (None,) * (PAGE_SIZE - 1))
    window.profiles[1] = replace(work, buttons=(button,), pages=(page, work.pages[1]))
    window._displayed_page = ("c" * 32, display_page_key(window.profiles[1], 0), 2)
    probe.capabilities = (probe.capabilities - {"page-prepare-v1"}) | {"cache-routes-v1"}
    controller.refresh()
    finish_preparation(controller)
    frames = probe._pin_transaction.frames
    assert any(b"CACHE_PIN_ROUTE" in frame and b" tile0 - " in frame for frame in frames)
    menu_frame = next(frame for frame in frames if b" page1 " in frame)
    menu_revision = menu_frame.split()[-2].decode()
    finish_pins(probe)
    assert not probe.pin_active
    window.on_page_list_requested("c" * 32, 0)
    assert window._page_menu_snapshot[1] == menu_revision
    window.on_page_list_requested("c" * 32, 0)
    assert window._page_menu_snapshot[1] != menu_revision


def test_menu_hint_is_renewed_after_selection(ranked):
    window, _, _, _, _ = ranked
    profile = window.profiles[1]
    transfer = "c" * 32
    first = window.prepare_page_menu_revision(transfer, profile)
    window.on_page_list_requested(transfer, 0)
    assert window._page_menu_snapshot[1] == first
    assert window.prepare_page_menu_revision(transfer, profile) is None
    window._page_menu_snapshot = None
    second = window.prepare_page_menu_revision(transfer, profile)
    assert second is not None and second != first
    window.on_page_list_requested(transfer, 0)
    assert window._page_menu_snapshot[1] == second


def test_closing_page_menu_resumes_prefetch_only_for_current_session(ranked):
    window, probe, controller, _, _ = ranked
    probe.capabilities = (probe.capabilities - {"page-prepare-v1"}) | {"cache-routes-v1"}
    controller.refresh()
    finish_preparation(controller)
    finish_pins(probe)
    controller.refresh()
    transfer = "c" * 32
    window.on_page_list_requested(transfer, 0)
    previous_revision = window._page_menu_snapshot[1]
    controller.refresh()
    assert controller.scheduler.plan is None
    close = f"DREAMPAD/1 PAGE_MENU_CLOSED {'a' * 32} {transfer}".encode()
    probe.handle_line(close)
    assert window._page_menu_snapshot is not None
    probe.capabilities |= {"page-menu-close-v1"}
    probe.handle_line(f"DREAMPAD/1 PAGE_MENU_CLOSED {'b' * 32} {transfer}".encode())
    probe.handle_line(f"DREAMPAD/1 PAGE_MENU_CLOSED {'a' * 32} {'d' * 32}".encode())
    assert window._page_menu_snapshot is not None
    window._page_list_deferred = (transfer, 0)
    probe.handle_line(close)
    assert window._page_menu_snapshot is None and window._page_list_deferred is None
    controller.refresh()
    finish_preparation(controller)
    route = next(frame for frame in probe._pin_transaction.frames if b" page1 " in frame)
    assert route.split()[-2].decode() != previous_revision


def test_changed_page_menu_does_not_reuse_prepared_revision(ranked):
    window, probe, controller, _, _ = ranked
    probe.capabilities = (probe.capabilities - {"page-prepare-v1"}) | {"cache-routes-v1"}
    controller.refresh()
    finish_preparation(controller)
    old_revision = next(
        frame.split()[-2].decode()
        for frame in probe._pin_transaction.frames if b" page1 " in frame
    )
    finish_pins(probe)
    work = window.profiles[1]
    changed = replace(work.pages[1], name="Renamed")
    window.profiles[1] = replace(work, pages=(work.pages[0], changed))
    window.on_page_list_requested("c" * 32, 0)
    assert window._page_menu_snapshot[1] != old_revision


def test_changed_footer_revision_rebuilds_route_hints(ranked):
    window, probe, controller, _, _ = ranked
    finish_preparation(controller)
    finish_pins(probe)
    controller.refresh()
    window.footer_navigation = (
        FooterNavigationConfig(target_profile_id="popular", target_page_id="popular-page"),
        FooterNavigationConfig(),
    )
    guard = probe.footer_guard
    assert guard is not None
    guard.committed = Revision("e" * 32, window.footer_navigation)
    controller.refresh()
    finish_preparation(controller)
    assert any(b" footer0 " + b"e" * 32 + b" " in frame
               for frame in probe._pin_transaction.frames)
    finish_pins(probe)
    controller.refresh()
    guard.committed = Revision("f" * 32, window.footer_navigation)
    controller.refresh()
    finish_preparation(controller)
    assert any(b" footer0 " + b"f" * 32 + b" " in frame
               for frame in probe._pin_transaction.frames)


def test_local_cache_prefetches_footer_targets_first(ranked):
    window, probe, controller, _, port = ranked
    probe.capabilities = (probe.capabilities - {"page-prepare-v1"}) | {"cache-routes-v1"}
    window.footer_navigation = (
        FooterNavigationConfig(target_profile_id="popular", target_page_id="popular-page"),
        FooterNavigationConfig(target_profile_id="work", target_page_id="neighbour"),
    )
    controller.refresh()
    finish_preparation(controller)
    finish_pins(probe)
    controller.refresh()
    assert [target.page.id for target in controller.scheduler.plan.targets[:3]] == [
        "popular-page", "neighbour", "home-page",
    ]
    first = controller.scheduler.plan.targets[0]
    controller.scheduler._pump()
    assert probe.pending_transfer is not None
    assert port.writes[-1].split()[-1].decode() == first.prepared.key


def test_identical_page_descriptions_keep_both_footer_routes(ranked):
    window, probe, controller, _, _ = ranked
    probe.capabilities = (probe.capabilities - {"page-prepare-v1"}) | {"cache-routes-v1"}
    slots = (None,) * PAGE_SIZE
    first = Profile("first", "First", (), pages=(Page("Shared", slots, id="a"),))
    second = Profile("second", "Second", (), pages=(Page("Shared", slots, id="b"),))
    window.profiles.extend((first, second))
    window.footer_navigation = (
        FooterNavigationConfig(target_profile_id="first", target_page_id="a"),
        FooterNavigationConfig(target_profile_id="second", target_page_id="b"),
    )
    guard = probe.footer_guard
    assert guard is not None
    guard.committed = Revision("e" * 32, window.footer_navigation)
    controller.refresh()
    finish_preparation(controller)
    frames = probe._pin_transaction.frames
    first_route = next(frame for frame in frames if b" footer0 " in frame)
    second_route = next(frame for frame in frames if b" footer1 " in frame)
    assert first_route.split()[-1] == second_route.split()[-1]
    finish_pins(probe)
    controller.refresh()
    targets = controller.scheduler.plan.targets
    assert sum(target.reference in (PageRef("first", "a"), PageRef("second", "b"))
               for target in targets) == 1
    prepared = controller.prepared_page_for(
        second.pages[0], 0, 1, window.device_page_buttons(second, 0), home=False,
    )
    assert prepared is not None and prepared.key.encode() == second_route.split()[-1]


def test_footer_hints_wait_for_matching_committed_configuration(ranked):
    window, probe, controller, _, _ = ranked
    finish_preparation(controller)
    finish_pins(probe)
    controller.refresh()
    guard = probe.footer_guard
    assert guard is not None
    old = window.footer_navigation
    guard.committed = Revision("e" * 32, old)
    window.footer_navigation = (
        FooterNavigationConfig(target_profile_id="popular", target_page_id="popular-page"),
        FooterNavigationConfig(),
    )
    controller.refresh()
    finish_preparation(controller)
    assert not any(b" footer0 " in frame for frame in probe._pin_transaction.frames)
    finish_pins(probe)
    controller.refresh()
    guard.committed = Revision("f" * 32, window.footer_navigation)
    controller.refresh()
    finish_preparation(controller)
    assert any(b" footer0 " + b"f" * 32 + b" " in frame
               for frame in probe._pin_transaction.frames)


def test_navigation_reuses_an_unchanged_prepared_page(ranked, monkeypatch):
    window, probe, controller, _, port = ranked
    finish_preparation(controller)
    finish_pins(probe)
    controller.refresh()
    window.adaptive_cache_runtime = type(
        "Runtime", (), {"prefetch": controller, "close": lambda _self: None},
    )()
    profile = window.profiles[1]
    page = profile.pages[1]
    buttons = window.device_page_buttons(profile, 1)
    prepared = controller.prepared_page_for(
        page, 1, len(profile.pages), buttons, home=False,
    )
    assert prepared is not None
    monkeypatch.setattr(
        "dreampad.device_probe.encode_page_frames",
        lambda *_args, **_kwargs: pytest.fail("The requested page was encoded again"),
    )

    window.send_profile_page(profile, 1)

    assert probe.pending_transfer is not None
    transfer, page_index = probe.pending_transfer
    assert page_index == 1
    assert port.writes[-1].startswith(
        f"DREAMPAD/1 PAGE_LOAD {probe.session_nonce} {transfer} ".encode()
    )
    assert port.writes[-1].split()[-1].decode() == prepared.key


def test_changed_profile_discards_obsolete_preparation(ranked):
    window, probe, controller, _, _ = ranked
    first = controller.ranked.job
    first.result(timeout=10)
    work = window.profiles[1]
    window.profiles[1] = replace(work, pages=(work.pages[0], replace(work.pages[1], name="Changed")))
    controller.refresh()
    assert not probe.pin_active
    assert controller.ranked.job is not first
    finish_preparation(controller)
    assert probe.pin_active


def test_legacy_firmware_uses_adjacent_prefetch(ranked):
    _, probe, controller, _, _ = ranked
    probe.capabilities -= {"cache-pin-v1"}
    probe.capabilities_changed.emit(probe.capabilities)
    controller.refresh()
    assert controller.scheduler.plan is not None
    assert [target.page.id for target in controller.scheduler.plan.targets] == ["neighbour"]
    assert not probe.pin_active


def test_profile_change_cancels_stale_pin_transaction(ranked):
    window, probe, controller, _, _ = ranked
    finish_preparation(controller)
    old = probe._pin_transaction
    work = window.profiles[1]
    window.profiles[1] = replace(work, pages=(work.pages[0], replace(work.pages[1], name="Changed")))
    controller.refresh()
    assert not probe.pin_active and controller.scheduler.plan is None
    probe.handle_line(b"DREAMPAD/1 CACHE_PIN_NEXT " + old.nonce + b" " + old.transfer + b" 0")
    assert not probe.pin_active


def test_ready_plan_retries_after_inflight_ping_without_waiting_for_next_poll(ranked):
    _, probe, controller, _, _ = ranked
    probe.pending = "e" * 32
    finish_preparation(controller)
    assert controller.ranked.phase == "ready" and not probe.pin_active
    probe.pending = None
    controller.ranked._advance()
    assert probe.pin_active
