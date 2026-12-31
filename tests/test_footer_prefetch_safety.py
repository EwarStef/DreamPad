from dataclasses import replace

from PySide6.QtWidgets import QApplication

from dreampad.app import FooterNavigationConfig, MainWindow, display_page_key
from dreampad.device_probe import DeviceProbe, FooterButton
from dreampad.profiles import Button
from test_device_probe import FakePort


def test_footer_event_uses_current_action_while_update_is_pending(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    profile = window.profiles[1]
    window._displayed_page = ("a" * 32, display_page_key(profile, 0), len(profile.pages))
    old = Button("footer", "Run", shortcut="Ctrl+A")
    new = replace(old, shortcut="Ctrl+B")
    window.footer_navigation = (FooterNavigationConfig(button=new), FooterNavigationConfig())
    window.device_probe.pending_footer_transfer = "b" * 32
    executed = []
    monkeypatch.setattr(window, "execute_device_button",
                        lambda _profile, button, *_args, **_kwargs: executed.append(button.shortcut))
    window.on_footer_navigation_requested("a" * 32, 0)
    assert executed == ["Ctrl+B"]
    window.device_probe.pending_footer_transfer = None
    window.close()
    app.processEvents()


def test_same_appearance_action_change_has_no_footer_revision(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    profile = window.profiles[1]
    window._displayed_page = ("a" * 32, display_page_key(profile, 0), len(profile.pages))
    old = Button("footer", "Run", icon="dreampad:copy", shortcut="Ctrl+A")
    new = replace(old, shortcut="Ctrl+B")
    initial = (FooterNavigationConfig(button=old), FooterNavigationConfig())
    window.footer_navigation = initial
    probe = window.device_probe
    port.opened = True
    probe.connected = True
    probe.session_nonce = "c" * 32
    probe.capabilities = frozenset({"footer-nav-v1"})
    visual = tuple(FooterButton(*window.footer_button_details(config)) for config in initial)
    probe.footer_buttons = visual
    probe.synced_footer = (probe.session_nonce, visual)
    window.footer_navigation = (FooterNavigationConfig(button=new), initial[1])
    window.sync_footer_navigation()
    assert probe.pending_footer_transfer is None and not port.writes
    executed = []
    monkeypatch.setattr(window, "execute_device_button",
                        lambda _profile, button, *_args, **_kwargs: executed.append(button.shortcut))
    probe.handle_line(f"DREAMPAD/1 FOOTER_PRESS {probe.session_nonce} {'a' * 32} 0".encode())
    assert executed == ["Ctrl+B"]
    window.close()
    app.processEvents()
