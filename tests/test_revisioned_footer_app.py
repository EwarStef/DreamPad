from dataclasses import replace

from PySide6.QtWidgets import QApplication

from dreampad.app import FooterNavigationConfig, MainWindow, display_page_key
from dreampad.experimental_pin_probe import ExperimentalPinProbe
from dreampad.profiles import Button
from dreampad.revisioned_prefetch_probe import PREFETCH_CAPABILITIES, RevisionedPrefetchProbe
from test_device_probe import FakePort
from test_revisioned_prefetch_probe import acknowledge, negotiate, press


def test_real_app_rejects_stale_footer_action_and_page(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: RevisionedPrefetchProbe(parent, port))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    probe = window.device_probe
    profile = window.profiles[1]
    page_id = "b" * 32
    port.opened = True
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"footer-nav-v1", "footer-state-v1", "footer-revision-v1", "footer-mode-v1"})
    negotiate(probe)
    window._displayed_page = (page_id, display_page_key(profile, 0), len(profile.pages))
    old_button = Button("footer", "Run", shortcut="Ctrl+A")
    config = (FooterNavigationConfig(button=old_button), FooterNavigationConfig())
    window.footer_navigation = config
    executed = []
    monkeypatch.setattr(window, "execute_device_button",
                        lambda _profile, button, *_args, **_kwargs: executed.append(button.shortcut))
    monkeypatch.setattr(window, "footer_button_details",
                        lambda item: ("Run", "", True) if item.button is not None else
                        ("Set target", "", False))
    probe.bind_footer_configuration(lambda: window.footer_navigation)
    window.sync_footer_navigation()
    initial = acknowledge(probe)
    press(probe, initial, page=page_id)
    assert not executed
    old = acknowledge(probe)
    press(probe, old, page="c" * 32)
    assert not executed
    press(probe, old, page=page_id)
    assert executed == ["Ctrl+A"]

    updated = (replace(config[0], button=replace(old_button, shortcut="Ctrl+B")), config[1])
    window.footer_navigation = updated
    window.sync_footer_navigation()
    press(probe, old, page=page_id)
    assert executed == ["Ctrl+A"]
    new = acknowledge(probe)
    press(probe, old, page=page_id)
    press(probe, new, page=page_id)
    assert executed == ["Ctrl+A", "Ctrl+B"]
    window.close()
    app.processEvents()


def test_adaptive_cache_toggle_keeps_revisioned_footer_single_dispatch(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: ExperimentalPinProbe(parent, port))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_usb_timer.stop()
    probe = window.device_probe
    port.opened = True
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = PREFETCH_CAPABILITIES | {"cache-pin-v1"}
    negotiate(probe)
    assert window.adaptive_cache_runtime is not None
    profile = window.profiles[1]
    page_id = "b" * 32
    window._displayed_page = (page_id, display_page_key(profile, 0), len(profile.pages))
    executed = []
    monkeypatch.setattr(window, "execute_device_button",
                        lambda _profile, button, *_args, **_kwargs: executed.append(button.shortcut))
    monkeypatch.setattr(window, "footer_button_details",
                        lambda item: ("Run", "", True) if item.button is not None else
                        ("Set target", "", False))
    window.footer_navigation = (
        FooterNavigationConfig(button=Button("footer", "Run", shortcut="Ctrl+A")), FooterNavigationConfig(),
    )
    window.sync_footer_navigation()
    acknowledge(probe)
    revision = acknowledge(probe)
    press(probe, revision, page=page_id)
    window.adaptive_cache_checkbox.setChecked(False)
    press(probe, revision, page=page_id)
    window.adaptive_cache_checkbox.setChecked(True)
    press(probe, revision, page=page_id)
    assert executed == ["Ctrl+A", "Ctrl+A", "Ctrl+A"]
    assert not any(b" SNAP_" in frame or b" LOCAL_" in frame for frame in port.writes)
    window.adaptive_cache_checkbox.setChecked(False)
    window.close()
    app.processEvents()
