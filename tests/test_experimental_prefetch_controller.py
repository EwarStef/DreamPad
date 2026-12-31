from dataclasses import replace
import os

import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from dreampad.app import MainWindow, display_page_key
from dreampad.profiles import Button, PAGE_SIZE, Page
from dreampad.experimental_prefetch_controller import ExperimentalPrefetchController
from dreampad.revisioned_prefetch_probe import RevisionedPrefetchProbe
from test_device_probe import FakePort
from test_revisioned_prefetch_probe import acknowledge, negotiate


@pytest.fixture
def setup(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: RevisionedPrefetchProbe(parent, port))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    probe = window.device_probe
    port.opened = True
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({
        "footer-nav-v1", "footer-state-v1", "footer-revision-v1", "footer-mode-v1",
        "page-v1", "grid-20-v1", "page-flow-v1", "icon-bulk-v1",
        "icon-cache-v2", "page-cache-v1", "page-prefetch-v1", "page-nav-v1",
    })
    negotiate(probe)
    controller = ExperimentalPrefetchController(window, probe)
    acknowledge(probe)
    profile = window.profiles[1]
    pages = tuple(Page(f"Page {index}", (None,) * PAGE_SIZE) for index in range(3))
    profile = replace(profile, pages=pages, selected_page_index=1)
    window.profiles[1] = profile
    window._displayed_page = ("b" * 32, display_page_key(profile, 1), len(profile.pages))
    yield window, probe, controller, profile
    controller.set_enabled(False)
    window.close()
    app.processEvents()


def reply(probe, command, suffix=""):
    return f"DREAMPAD/1 {command} {probe.session_nonce} {probe.pending_transfer[0]}{suffix}".encode()


def finish_hit(probe):
    index = probe.pending_transfer[1]
    probe.handle_line(reply(probe, "PAGE_HIT"))
    probe.handle_line(reply(probe, "PAGE_OK", f" {index}"))


def finish_abort(probe):
    probe.handle_line(reply(probe, "PAGE_MISS"))
    assert probe.prefetch_abort_sent
    probe.handle_line(reply(probe, "PAGE_ABORTED"))


def test_prefetch_is_disabled_by_default_and_stages_adjacent_pages_when_enabled(setup):
    _, probe, controller, _ = setup
    controller.refresh()
    controller.scheduler._pump()
    assert not probe.prefetch_active
    controller.set_enabled(True)
    controller.scheduler._pump()
    assert probe.prefetch_active and probe.pending_transfer[1] == 2
    finish_hit(probe)
    controller.scheduler._pump()
    assert probe.prefetch_active and probe.pending_transfer[1] == 0
    finish_hit(probe)
    assert not probe.prefetch_active
    controller.refresh()
    controller.scheduler._pump()
    assert not probe.prefetch_active


@pytest.mark.parametrize("with_prefetch", [False, True])
def test_home_request_from_other_home_profile_page(setup, with_prefetch):
    window, probe, controller, _ = setup
    window.auto_send_profile.setChecked(False)
    window.send_page_button.setEnabled(False)
    profile = window.profiles[0]
    pages = (profile.pages[0], Page("Other", (None,) * PAGE_SIZE))
    profile = replace(profile, pages=pages, selected_page_index=1)
    window.profiles[0] = profile
    window.list.setCurrentRow(0)
    window._displayed_page = ("b" * 32, display_page_key(profile, 1), len(pages))
    window.send_page_button.setEnabled(True)
    probe.capabilities |= {"home-v1", "home-nav-v1"}
    if with_prefetch:
        controller.set_enabled(True)
        controller.scheduler._pump()
        assert probe.prefetch_active
    probe.handle_line(f"DREAMPAD/1 HOME_REQUEST {probe.session_nonce} {'b' * 32}".encode())
    if with_prefetch:
        assert probe.prefetch_cancel_requested
        finish_abort(probe)
    assert probe.pending_transfer is not None
    assert window._pending_display_page[1][:2] == (profile.id, 0)


def test_profile_edit_replaces_plan_and_cancels_stale_prefetch(setup):
    window, probe, controller, profile = setup
    controller.set_enabled(True)
    controller.scheduler._pump()
    pages = (*profile.pages[:2], replace(profile.pages[2], name="Edited"))
    window.profiles[1] = replace(profile, pages=pages)
    controller.refresh()
    assert probe.prefetch_cancel_requested
    finish_abort(probe)
    controller.scheduler._pump()
    assert probe.prefetch_active
    assert controller.scheduler.plan.targets[0].page.name == "Edited"


def test_foreground_change_takes_priority_over_prefetch(setup, monkeypatch):
    window, probe, controller, profile = setup
    actions = []
    monkeypatch.setattr(window, "maybe_auto_send_foreground_profile", lambda: actions.append("foreground"))
    controller.set_enabled(True)
    controller.scheduler._pump()
    window.foreground_profile = replace(profile, id="other-profile")
    window.auto_send_profile.setChecked(True)
    window._navigation_override = None
    controller.refresh()
    assert not actions and probe.prefetch_cancel_requested
    finish_abort(probe)
    assert actions == ["foreground"]


def test_manual_send_waits_for_prefetch_cancellation(setup, monkeypatch):
    window, probe, controller, _ = setup
    actions = []
    monkeypatch.setattr(window, "send_selected_page", lambda: actions.append("manual"))
    controller.set_enabled(True)
    controller.scheduler._pump()
    window.send_page_button.clicked.emit()
    assert not actions and probe.prefetch_cancel_requested
    finish_abort(probe)
    assert actions == ["manual"]


def test_missing_external_icon_is_reported_without_starting_prefetch(setup):
    window, probe, controller, profile = setup
    button = Button("icon", "", icon="missing.png")
    target = replace(profile.pages[2], slots=("icon",) + (None,) * (PAGE_SIZE - 1))
    window.profiles[1] = replace(profile, buttons=(*profile.buttons, button), pages=(*profile.pages[:2], target))
    errors = []
    controller.failed.connect(errors.append)
    controller.set_enabled(True)
    assert errors and "Cannot prepare adjacent pages" in errors[0]
    assert not probe.prefetch_active and controller.scheduler.plan is None


def test_manual_profile_change_takes_priority_over_prefetch(setup, monkeypatch):
    window, probe, controller, _ = setup
    controller.set_enabled(True)
    controller.scheduler._pump()
    window.auto_send_profile.setChecked(False)
    window._navigation_override = None
    window.list.setCurrentRow(0)
    actions = []
    monkeypatch.setattr(window, "maybe_send_manual_profile", lambda: actions.append("manual profile"))
    controller.refresh()
    assert probe.prefetch_cancel_requested and not actions
    finish_abort(probe)
    assert actions == ["manual profile"]


def test_updated_external_icon_invalidates_prefetch_plan(setup, tmp_path):
    window, probe, controller, profile = setup
    probe.capabilities |= {"icon-raw-v1", "icon-fit-v1"}
    icon = tmp_path / "icon.png"
    image = QImage(72, 72, QImage.Format.Format_RGB32)
    image.fill(QColor("red"))
    assert image.save(str(icon))
    button = Button("icon", "", icon=str(icon))
    target = replace(profile.pages[2], slots=("icon",) + (None,) * (PAGE_SIZE - 1))
    window.profiles[1] = replace(profile, buttons=(*profile.buttons, button), pages=(*profile.pages[:2], target))
    controller.set_enabled(True)
    controller.scheduler._pump()
    assert probe.prefetch_active
    stamp = icon.stat().st_mtime_ns
    image.fill(QColor("blue"))
    assert image.save(str(icon))
    os.utime(icon, ns=(stamp + 2_000_000_000, stamp + 2_000_000_000))
    controller.refresh()
    assert probe.prefetch_cancel_requested
    finish_abort(probe)
    controller.scheduler._pump()
    assert probe.prefetch_active


def test_dynamic_label_change_invalidates_prefetch_plan(setup, monkeypatch):
    window, probe, controller, profile = setup
    button = Button("dynamic", "First")
    target = replace(profile.pages[2], slots=("dynamic",) + (None,) * (PAGE_SIZE - 1))
    window.profiles[1] = replace(profile, buttons=(*profile.buttons, button), pages=(*profile.pages[:2], target))
    label = ["First"]
    original = window.device_page_buttons
    monkeypatch.setattr(
        window, "device_page_buttons",
        lambda profile, index: tuple(
            replace(item, name=label[0]) if item.id == "dynamic" else item
            for item in original(profile, index)
        ),
    )
    controller.set_enabled(True)
    controller.scheduler._pump()
    label[0] = "Second"
    controller.refresh()
    assert probe.prefetch_cancel_requested
    finish_abort(probe)
    controller.scheduler._pump()
    assert any(item.name == "Second" for item in controller.scheduler.plan.targets[0].buttons)


def test_manual_send_is_not_replaced_by_automatic_foreground_update(setup, monkeypatch):
    window, probe, controller, profile = setup
    actions = []
    monkeypatch.setattr(window, "send_selected_page", lambda: actions.append("manual"))
    monkeypatch.setattr(window, "maybe_auto_send_foreground_profile", lambda: actions.append("automatic"))
    controller.set_enabled(True)
    controller.scheduler._pump()
    window.send_page_button.clicked.emit()
    window.foreground_profile = replace(profile, id="other-profile")
    window._navigation_override = None
    controller.refresh()
    finish_abort(probe)
    assert actions == ["manual"]


def test_queued_device_request_is_not_replaced_by_foreground_update(setup, monkeypatch):
    window, probe, controller, profile = setup
    actions = []
    monkeypatch.setattr(window, "_handle_device_page_requested",
                        lambda _transfer, _index, **_kwargs: actions.append("device"))
    monkeypatch.setattr(window, "maybe_auto_send_foreground_profile", lambda: actions.append("automatic"))
    controller.set_enabled(True)
    controller.scheduler._pump()
    probe.handle_line(f"DREAMPAD/1 PAGE_REQUEST {probe.session_nonce} {'b' * 32} 2".encode())
    window.foreground_profile = replace(profile, id="other-profile")
    window._navigation_override = None
    controller.refresh()
    finish_abort(probe)
    assert actions == ["device"]


def test_disabling_prefetch_cancels_staging_and_keeps_it_off(setup):
    _, probe, controller, _ = setup
    controller.set_enabled(True)
    controller.scheduler._pump()
    controller.set_enabled(False)
    assert probe.prefetch_cancel_requested
    finish_abort(probe)
    controller.refresh()
    controller.scheduler._pump()
    assert not probe.prefetch_active and controller.scheduler.plan is None


def test_missing_safe_capability_disables_plan_with_error(setup):
    _, probe, controller, _ = setup
    errors = []
    controller.failed.connect(errors.append)
    probe.capabilities -= {"footer-mode-v1"}
    controller.set_enabled(True)
    controller.scheduler._pump()
    assert errors == ["Prefetch cannot run: required device capabilities are unavailable"]
    assert not probe.prefetch_active and controller.scheduler.plan is None


def test_prefetch_replans_after_capability_loss_and_recovery(setup):
    _, probe, controller, _ = setup
    controller.set_enabled(True)
    controller.scheduler._pump()
    finish_hit(probe)
    controller.scheduler._pump()
    finish_hit(probe)
    probe.capabilities -= {"page-prefetch-v1"}
    probe.capabilities_changed.emit(probe.capabilities)
    assert controller.scheduler.plan is None
    probe.capabilities |= {"page-prefetch-v1"}
    probe.capabilities_changed.emit(probe.capabilities)
    controller.refresh()
    controller.scheduler._pump()
    assert probe.prefetch_active


def test_real_page_completion_automatically_creates_adjacent_plan(setup):
    window, probe, controller, profile = setup
    controller.set_enabled(True)
    window._pending_display_page = ("c" * 32, display_page_key(profile, 1), len(profile.pages))
    probe.page_sent.emit("Page sent")
    assert controller.scheduler.plan.displayed_transfer == "c" * 32
    assert [target.index for target in controller.scheduler.plan.targets] == [2, 0]
    controller.scheduler._pump()
    assert probe.prefetch_active and probe.pending_transfer[1] == 2
