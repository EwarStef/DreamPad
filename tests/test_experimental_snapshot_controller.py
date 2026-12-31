from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

from dreampad.profiles import PAGE_SIZE, Button, Page, Profile
from dreampad.experimental_snapshot_bundle import SnapshotBundle
from dreampad.experimental_snapshot_controller import ExperimentalSnapshotController
from dreampad.experimental_snapshot_manifest import encode_manifest


class ImmediateExecutor:
    def submit(self, function, request):
        future = Future()
        try:
            future.set_result(function(request))
        except Exception as exc:
            future.set_exception(exc)
        return future

    def shutdown(self, **_kwargs):
        pass


class Probe(QObject):
    snapshot_finished = Signal(object, bool)
    snapshot_failed = Signal(str)
    snapshot_progress = Signal(object)

    def __init__(self):
        super().__init__()
        self.port = self
        self.connected = True
        self.session_nonce = "a" * 32
        self.capabilities = frozenset({"snapshot-sync-v1", "clock-v1"})
        self.icon_base = Path.cwd()
        self.device_theme = "dark"
        self.snapshot_active = False
        self.pin_active = False
        self.prefetch_active = False
        self.pending = self.pending_transfer = self.pending_footer_transfer = None
        self.awaiting_footer_state = self.pending_display_brightness = self.pending_page_display = None
        self.started = []
        self.cancelled = False

    def isOpen(self):
        return self.connected

    def prefetch_ready(self):
        return True

    def begin_snapshot_sync(self, bundle):
        self.snapshot_active = True
        self.started.append(bundle)

    def cancel_snapshot_sync(self):
        if self.snapshot_active:
            self.cancelled = True

    def finish(self, generation=1, cancelled=False):
        self.snapshot_active = False
        self.snapshot_finished.emit(generation, cancelled)


class Window(QObject):
    def __init__(self):
        super().__init__()
        self.timer = QTimer(self)
        self.profiles = [
            Profile("home", "Home", (), pages=(Page("Home", (None,) * PAGE_SIZE, id="home"),)),
            Profile("cad", "CAD", (), pages=(Page("A", (None,) * PAGE_SIZE, id="a"),
                                              Page("B", (None,) * PAGE_SIZE, id="b"))),
            Profile("disabled", "Disabled", (), enabled=False),
        ]

    def device_page_buttons(self, profile, _index):
        return profile.buttons


class Prefetch(QObject):
    def __init__(self, probe):
        super().__init__()
        self.probe = probe
        self.window = Window()
        self.stamps = ()

    def _icon_stamps(self, _targets):
        return self.stamps


@pytest.fixture
def setup(monkeypatch):
    app = QApplication.instance() or QApplication([])
    clock = [0.0]
    monkeypatch.setattr("dreampad.experimental_snapshot_controller.time.monotonic", lambda: clock[0])
    monkeypatch.setattr(
        "dreampad.experimental_snapshot_controller.ThreadPoolExecutor", lambda **_kwargs: ImmediateExecutor()
    )
    requests = []
    bundle = SnapshotBundle(encode_manifest("b" * 32, []), (), ())
    monkeypatch.setattr(
        "dreampad.experimental_snapshot_controller._prepare", lambda request: requests.append(request) or bundle
    )
    probe = Probe()
    prefetch = Prefetch(probe)
    controller = ExperimentalSnapshotController(prefetch, probe)
    yield controller, probe, prefetch, requests, clock, bundle
    controller.close()
    app.processEvents()


def advance(controller, clock):
    clock[0] += 61
    controller.refresh()
    controller.refresh()


def test_opt_in_debounce_builds_all_enabled_profiles_and_only_once(setup):
    controller, probe, _, requests, clock, bundle = setup
    controller.refresh()
    assert not requests
    controller.set_enabled(True)
    controller.refresh()
    assert not requests
    advance(controller, clock)
    assert probe.started == [bundle]
    assert [(ref.profile_id, ref.page_id) for ref, _ in requests[0].targets] == [
        ("home", "home"), ("cad", "a"), ("cad", "b")
    ]
    assert requests[0].targets[0][1].home
    probe.finish(4)
    assert controller.published.revision == "b" * 32 and controller.published.generation == 4
    controller.refresh()
    assert len(probe.started) == 1


def test_edit_cancels_stale_upload_and_rebuilds_after_quiet_period(setup):
    controller, probe, prefetch, requests, clock, _ = setup
    controller.set_enabled(True)
    advance(controller, clock)
    profile = prefetch.window.profiles[1]
    prefetch.window.profiles[1] = replace(profile, pages=(replace(profile.pages[0], name="Edited"), profile.pages[1]))
    controller.refresh()
    assert probe.cancelled
    probe.finish(2, cancelled=True)
    controller.refresh()
    assert len(requests) == 1
    advance(controller, clock)
    assert len(requests) == 2 and len(probe.started) == 2
    assert requests[1].targets[1][1].page.name == "Edited"


def test_foreground_busy_defers_upload_and_reconnect_resynchronizes(setup):
    controller, probe, _, requests, clock, _ = setup
    probe.prefetch_active = True
    controller.set_enabled(True)
    advance(controller, clock)
    assert len(requests) == 1 and not probe.started
    probe.prefetch_active = False
    controller.refresh()
    probe.finish()
    probe.connected = False
    controller.refresh()
    probe.connected = True
    probe.session_nonce = "b" * 32
    controller.refresh()
    advance(controller, clock)
    assert len(probe.started) == 2 and len(requests) == 2


def test_regular_ping_nonce_changes_do_not_prevent_preparation(setup):
    controller, probe, _, requests, clock, _ = setup
    controller.set_enabled(True)
    for index in range(1, 7):
        clock[0] += 1
        probe.session_nonce = f"{index:032x}"
        controller.refresh()
    controller.refresh()
    assert len(requests) == 1 and len(probe.started) == 1


def test_transient_capability_refresh_preserves_published_snapshot(setup):
    controller, probe, _, requests, clock, _ = setup
    controller.set_enabled(True)
    advance(controller, clock)
    probe.finish(4)
    published = controller.published
    capabilities = probe.capabilities
    probe.capabilities = frozenset()
    controller.refresh()
    assert controller.published == published
    probe.capabilities = capabilities
    controller.refresh()
    assert controller.published == published
    advance(controller, clock)
    assert len(probe.started) == 1 and len(requests) == 1


def test_capability_loss_or_disconnect_invalidates_published_snapshot(setup):
    controller, probe, _, _, clock, _ = setup
    controller.set_enabled(True)
    advance(controller, clock)
    probe.finish(4)
    probe.capabilities = frozenset({"clock-v1"})
    controller.refresh()
    assert controller.published is None
    probe.capabilities = frozenset({"snapshot-sync-v1", "clock-v1"})
    controller.refresh()
    advance(controller, clock)
    probe.finish(5)
    assert controller.published is not None
    probe.connected = False
    probe.capabilities = frozenset()
    controller.refresh()
    assert controller.published is None


def test_missing_capabilities_cancel_an_inflight_snapshot(setup):
    controller, probe, _, _, clock, _ = setup
    controller.set_enabled(True)
    advance(controller, clock)
    assert probe.snapshot_active
    probe.capabilities = frozenset()
    controller.refresh()
    assert probe.cancelled and controller.published is None


def test_upload_starts_between_periodic_pings(setup):
    controller, probe, _, _, clock, _ = setup
    probe.pending = "ping"
    controller.set_enabled(True)
    advance(controller, clock)
    assert controller.bundle is not None and not probe.started
    probe.pending = None
    controller._advance()
    assert len(probe.started) == 1


def test_error_does_not_retry_until_inputs_change(setup):
    controller, probe, prefetch, requests, clock, _ = setup
    errors = []
    controller.failed.connect(errors.append)
    controller.set_enabled(True)
    advance(controller, clock)
    probe.snapshot_active = False
    probe.snapshot_failed.emit("NO_SPACE")
    advance(controller, clock)
    assert errors == ["NO_SPACE"] and len(probe.started) == 1
    prefetch.stamps = (("icon.png", 1, 2),)
    controller.refresh()
    advance(controller, clock)
    assert len(requests) == 2 and len(probe.started) == 2


def test_changed_snapshot_attempts_are_rate_limited(setup):
    controller, probe, prefetch, requests, clock, _ = setup
    controller.set_enabled(True)
    advance(controller, clock)
    probe.finish()
    invalidated = []
    controller.invalidated.connect(lambda: invalidated.append(True))
    prefetch.stamps = (("icon.png", 1, 2),)
    controller.refresh()
    assert invalidated == [True] and controller.published is None
    clock[0] += 6
    controller.refresh()
    assert len(requests) == 1
    clock[0] += 55
    controller.refresh()
    controller.refresh()
    assert len(requests) == 2 and len(probe.started) == 2


def test_dynamic_integration_profile_is_snapshotted_and_changes_invalidate_it(setup):
    controller, probe, prefetch, requests, clock, _ = setup
    profile = prefetch.window.profiles[1]
    button = Button("live", "Live", action_type="integration")
    page = replace(profile.pages[0], slots=("live",) + (None,) * (PAGE_SIZE - 1))
    prefetch.window.profiles[1] = replace(profile, buttons=(button,), pages=(page, profile.pages[1]))
    controller.set_enabled(True)
    advance(controller, clock)
    assert {ref.profile_id for ref, _ in requests[0].targets} == {"home", "cad"}
    probe.finish()
    prefetch.window.profiles[1] = replace(
        prefetch.window.profiles[1], buttons=(replace(button, name="Changed"),))
    controller.refresh()
    assert controller.published is None
    advance(controller, clock)
    assert len(probe.started) == 2


def test_snapshot_is_built_when_all_profiles_are_dynamic(setup):
    controller, probe, prefetch, _, clock, _ = setup
    button = Button("live", "Live", action_type="integration")
    page = Page("Live", ("live",) + (None,) * (PAGE_SIZE - 1), id="live")
    prefetch.window.profiles = [Profile("dynamic", "Dynamic", (), buttons=(button,), pages=(page,))]
    controller.set_enabled(True)
    advance(controller, clock)
    assert len(probe.started) == 1


def test_adding_dynamic_button_invalidates_previous_local_snapshot(setup):
    controller, probe, prefetch, requests, clock, _ = setup
    controller.set_enabled(True)
    advance(controller, clock)
    probe.finish()
    invalidations = []
    controller.invalidated.connect(lambda: invalidations.append(True))
    profile = prefetch.window.profiles[1]
    button = Button("live", "Live", action_type="integration")
    page = replace(profile.pages[0], slots=("live",) + (None,) * (PAGE_SIZE - 1))
    prefetch.window.profiles[1] = replace(profile, buttons=(button,), pages=(page, profile.pages[1]))
    controller.refresh()
    assert invalidations == [True] and controller.published is None
    advance(controller, clock)
    assert {ref.profile_id for ref, _ in requests[-1].targets} == {"home", "cad"}


def test_dynamic_button_added_during_upload_prevents_publication(setup):
    controller, probe, prefetch, _, clock, _ = setup
    controller.set_enabled(True)
    advance(controller, clock)
    profile = prefetch.window.profiles[1]
    button = Button("live", "Live", action_type="integration")
    page = replace(profile.pages[0], slots=("live",) + (None,) * (PAGE_SIZE - 1))
    prefetch.window.profiles[1] = replace(profile, buttons=(button,), pages=(page, profile.pages[1]))
    probe.finish()
    assert controller.published is None
    assert controller.request is not None
    assert {ref.profile_id for ref, _ in controller.request.targets} == {"home", "cad"}


def test_changed_dynamic_presentation_invalidates_the_snapshot(setup, monkeypatch):
    controller, probe, prefetch, requests, clock, _ = setup
    profile = prefetch.window.profiles[1]
    button = Button("live", "Live", action_type="integration")
    page = replace(profile.pages[0], slots=("live",) + (None,) * (PAGE_SIZE - 1))
    prefetch.window.profiles[1] = replace(profile, buttons=(button,), pages=(page, profile.pages[1]))
    display = ["First"]
    monkeypatch.setattr(
        prefetch.window, "device_page_buttons",
        lambda profile, _index: tuple(replace(item, name=display[0]) if item.id == "live" else item
                                      for item in profile.buttons),
    )
    controller.set_enabled(True)
    advance(controller, clock)
    probe.finish()
    display[0] = "Second"
    controller.refresh()
    assert controller.published is None
    advance(controller, clock)
    assert len(requests) == 2
    assert any(item.name == "Second" for _, target in requests[-1].targets for item in target.buttons)


def test_unassigned_integration_does_not_exclude_profile(setup):
    controller, _, prefetch, requests, clock, _ = setup
    profile = prefetch.window.profiles[1]
    prefetch.window.profiles[1] = replace(
        profile, buttons=(Button("unused", "Unused", action_type="integration"),))
    controller.set_enabled(True)
    advance(controller, clock)
    assert {ref.profile_id for ref, _ in requests[0].targets} == {"home", "cad"}


def test_edit_just_before_publication_is_not_marked_current(setup):
    controller, probe, prefetch, _, clock, _ = setup
    synchronized = []
    controller.synchronized.connect(synchronized.append)
    controller.set_enabled(True)
    advance(controller, clock)
    prefetch.stamps = (("icon.png", 1, 2),)
    probe.finish(1)
    assert not synchronized and controller.published is None
    advance(controller, clock)
    assert len(probe.started) == 2
