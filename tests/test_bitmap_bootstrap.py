import os
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

from dreampad.app import FooterNavigationConfig, MainWindow, display_page_key
from dreampad.bitmap_boot_probe import BitmapBootProbe
from dreampad.bitmap_bootstrap import (
    BitmapBootstrap, BitmapSnapshot, bitmap_identity, bitmap_targets, load_bitmap_state, save_bitmap_state,
)
from dreampad.footer_revision_guard import FooterRevisionGuard
from dreampad.profiles import Button, PAGE_SIZE, Page, Profile
from dreampad.revisioned_prefetch_probe import PREFETCH_CAPABILITIES
from test_device_probe import FakePort


def home_profile():
    button = Button("cache-action", "Action")
    return Profile("home", "Home", (), (button,), (
        Page("Home", (None,) * PAGE_SIZE, "home"),
        Page("Cache 1", (button.id,) + (None,) * (PAGE_SIZE - 1)),
        Page("Cache 2", (None,) * PAGE_SIZE),
    ))


def test_snapshot_identity_survives_reordering_but_detects_content_change():
    profile = home_profile()
    key, signature = bitmap_identity(profile, 1)
    reordered = replace(profile, pages=(profile.pages[2], profile.pages[0], profile.pages[1]))
    assert bitmap_identity(reordered, 2) == (key, signature)
    edited = replace(profile, buttons=(replace(profile.buttons[0], name="Different"),))
    assert bitmap_identity(edited, 1)[0] == key
    assert bitmap_identity(edited, 1)[1] != signature
    duplicate = replace(profile, pages=profile.pages + (replace(profile.pages[1], id="duplicate"),))
    with pytest.raises(ValueError, match="exactly one"):
        bitmap_targets([duplicate])


def test_local_bitmap_state_reconciles_switches_and_reconnect(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = BitmapBootProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"bitmap-boot-v1", "bitmap-local-v1"})
    profile = home_profile()
    footer = (FooterNavigationConfig(), FooterNavigationConfig())
    snapshots = [
        BitmapSnapshot(profile.id, profile.pages[i].id, *bitmap_identity(profile, i), "c" * 32, footer)
        for i in (1, 2)
    ]
    save_bitmap_state(tmp_path / "bitmap_boot_state.json", "d" * 32, snapshots)

    class Label:
        def setText(self, text):
            self.text = text

    class Window(QObject):
        def __init__(self):
            super().__init__()
            self.path = tmp_path / "profiles.json"
            self.profiles = [profile]
            self.page_transfer_status = Label()
            self._displayed_page = None
            self.errors = []
            self.sent = []

        def notify_hidden_error(self, message):
            self.errors.append(message)

        def apply_local_bitmap_page(self, profile_id, page_id, index, transfer):
            current = self.profiles[0]
            assert profile_id == current.id and page_id == current.pages[index].id
            self._displayed_page = (transfer, display_page_key(current, index), len(current.pages))

        def select_local_bitmap_page(self, profile_id, page_id, index):
            current = self.profiles[0]
            assert profile_id == current.id and page_id == current.pages[index].id
            self.profiles[0] = replace(current, selected_page_index=index)

        def send_profile_page(self, current, index):
            self.sent.append((current.id, index))

    window = Window()
    boot = BitmapBootstrap(window, probe)
    boot.timer.stop()
    readiness_writes = []
    boot.readiness_changed.connect(lambda: readiness_writes.append(tuple(port.writes)))
    state = (f"DREAMPAD/1 BITMAP_STATE {'a' * 32} {'d' * 32} "
             f"{snapshots[0].key} {'c' * 32} {snapshots[1].key} {'c' * 32} 1").encode()

    def report(slot, transfer, index):
        probe.handle_line(f"DREAMPAD/1 BITMAP_CURRENT {'a' * 32} {'d' * 32} "
                          f"{snapshots[0].key} {'c' * 32} {snapshots[1].key} {'c' * 32} 1 "
                          f"{slot} {transfer} {index} 3".encode())
        probe.handle_line(state)

    report(0, "1" * 32, 1)
    assert probe.bitmap_ready
    assert any(b"BITMAP_LOCAL_MAP" in frame for frame in readiness_writes[0])
    assert probe._bitmap_displayed == ("1" * 32, 0, "c" * 32)
    assert port.writes[-1] == f"DREAMPAD/1 BITMAP_LOCAL_ACK {'a' * 32} {'d' * 32} {'1' * 32}\n".encode()
    boot.advance()
    assert (f"DREAMPAD/1 BITMAP_LOCAL_MAP {'a' * 32} {snapshots[0].key} 1 "
            f"{snapshots[1].key} 2 3\n").encode() in port.writes
    probe.handle_line(f"DREAMPAD/1 BITMAP_LOCAL_MAP_OK {'a' * 32} 1 2 3".encode())
    assert boot.local_map_ack == (1, 2, 3)
    cancelled = []
    with monkeypatch.context() as patch:
        patch.setattr(probe, "cancel_prefetch", lambda: cancelled.append(True))
        probe.prefetch_active = True
        boot.advance()
        assert not cancelled and window._displayed_page[0] == "1" * 32
        assert probe._bitmap_displayed == ("1" * 32, 0, "c" * 32)
        probe.prefetch_active = False
    probe.pending = "e" * 32
    boot.advance()
    assert window._displayed_page[0] == "1" * 32
    probe.pending = None
    probe.pending_transfer = ("f" * 32, 0)
    report(1, "2" * 32, 2)
    assert window._displayed_page is None
    assert probe._bitmap_displayed is None
    assert not any(b"BITMAP_LOCAL_ACK" in frame and b"2" * 32 in frame for frame in port.writes)
    probe.pending_transfer = None
    boot.advance()
    assert window._displayed_page[0] == "2" * 32
    assert probe._bitmap_displayed == ("2" * 32, 1, "c" * 32)
    assert port.writes[-1].endswith(f"{'d' * 32} {'2' * 32}\n".encode())
    assert not any(b"PAGE_REQUEST" in frame for frame in port.writes)

    window._displayed_page = None
    probe._bitmap_displayed = None
    report(0, "3" * 32, 1)
    assert window._displayed_page[0] == "3" * 32
    assert probe._bitmap_displayed == ("3" * 32, 0, "c" * 32)
    probe.pending_transfer = ("f" * 32, 0)
    report(0, "4" * 32, 1)
    window.profiles[0] = replace(profile, buttons=(replace(profile.buttons[0], name="Edited"),))
    probe.pending_transfer = None
    boot.advance()
    assert not probe.bitmap_ready and probe._bitmap_displayed is None
    assert "no longer matches" in window.errors[-1]
    assert not any(b"BITMAP_LOCAL_ACK" in frame and b"4" * 32 in frame for frame in port.writes)
    window.profiles[0] = profile
    report(0, "3" * 32, 1)
    window.profiles[0] = replace(profile, pages=(profile.pages[2], profile.pages[0], profile.pages[1]))
    report(0, "3" * 32, 1)
    assert window._displayed_page is None
    assert probe._bitmap_displayed is None
    assert window.profiles[0].selected_page_index == 2
    boot.advance()
    assert window.sent == [("home", 2)]
    assert b" 2 " in port.writes[-1] and port.writes[-1].endswith(b" 0 3\n")
    current = window.profiles[0]
    window._displayed_page = ("5" * 32, display_page_key(current, 2), 3)
    probe._bitmap_displayed = ("5" * 32, 0, "c" * 32)
    report(0, "5" * 32, 2)
    boot.advance()
    assert boot.resync_slot is None and window.sent == [("home", 2)]
    probe.handle_line(state)
    assert probe.bitmap_ready
    probe.handle_line(f"DREAMPAD/1 BITMAP_CURRENT {'a' * 32} malformed".encode())
    assert not probe.bitmap_ready
    assert probe._bitmap_displayed is None
    assert "Invalid visible" in window.errors[-1]
    probe.close()
    app.processEvents()


def test_main_window_rebinds_local_bitmap_and_rejects_old_navigation(tmp_path):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    window = MainWindow(tmp_path / "profiles.json",
                        device_probe_factory=lambda parent: BitmapBootProbe(parent, port=port))
    window.timer.stop()
    window.auto_usb_timer.stop()
    window.bitmap_bootstrap.timer.stop()
    home = home_profile()
    window.profiles = [home]
    window.refresh(0)
    window._displayed_page = ("1" * 32, display_page_key(home, 1), len(home.pages))
    window.apply_local_bitmap_page(home.id, home.pages[2].id, 2, "2" * 32)
    assert window._displayed_page == ("2" * 32, display_page_key(home, 2), 3)
    assert window.profiles[0].selected_page_index == 2
    window.on_device_page_requested("1" * 32, 1)
    assert window._displayed_page[0] == "2" * 32
    assert "stale" in window.page_transfer_status.text()
    window.close()
    app.processEvents()


def test_ready_status_can_send_selected_cached_page_before_status_tail(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    window = MainWindow(tmp_path / "profiles.json",
                        device_probe_factory=lambda parent: BitmapBootProbe(parent, port=port))
    window.timer.stop()
    window.auto_usb_timer.stop()
    window.bitmap_bootstrap.timer.stop()
    profile = replace(home_profile(), selected_page_index=1)
    window.profiles = [profile]
    window.foreground_profile = profile
    window._auto_pending_page_key = None
    window._auto_failed_page_key = None
    window._navigation_override = None
    window.auto_send_profile.setChecked(True)
    for method in ("sync_footer_navigation", "_sync_adaptive_cache_runtime", "refresh_icon_theme",
                   "refresh_integration_icons", "sync_button_states", "sync_profile_meta"):
        monkeypatch.setattr(window, method, lambda: None)
    footer = (FooterNavigationConfig(), FooterNavigationConfig())
    snapshots = [
        BitmapSnapshot(profile.id, profile.pages[i].id, *bitmap_identity(profile, i), "c" * 32, footer)
        for i in (1, 2)
    ]
    save_bitmap_state(tmp_path / "bitmap_boot_state.json", "d" * 32, snapshots)
    probe = window.device_probe
    port.opened = True
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"page-v1", "bitmap-boot-v1", "bitmap-local-v1"})
    probe.bitmap_capability_seen = True
    probe.request_bitmap_state()
    probe.handle_line(f"DREAMPAD/1 BITMAP_CURRENT {'a' * 32} {'d' * 32} "
                      f"{snapshots[0].key} {'c' * 32} {snapshots[1].key} {'c' * 32} 1 "
                      "- - 0 0".encode())
    assert probe.pending_transfer is not None, window.page_transfer_status.text()
    transfer, index = probe.pending_transfer
    assert any(frame.startswith(b"DREAMPAD/1 BITMAP_SHOW ") for frame in port.writes)
    probe.handle_line(f"DREAMPAD/1 BITMAP_STATE {'a' * 32} {'d' * 32} "
                      f"{snapshots[0].key} {'c' * 32} {snapshots[1].key} {'c' * 32} 1".encode())
    assert probe.pending_transfer == (transfer, index)
    probe.handle_line(f"DREAMPAD/1 PAGE_HIT {'a' * 32} {transfer}".encode())
    probe.handle_line(f"DREAMPAD/1 PAGE_OK {'a' * 32} {transfer} {index}".encode())
    assert window._displayed_page == (transfer, display_page_key(profile, 1), len(profile.pages))
    window.close()
    app.processEvents()


def test_invalid_current_does_not_complete_bitmap_status():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = BitmapBootProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"bitmap-boot-v1", "bitmap-local-v1"})
    errors = []
    probe.bitmap_error.connect(errors.append)
    probe.request_bitmap_state()
    probe.handle_line(f"DREAMPAD/1 BITMAP_CURRENT {'a' * 32} malformed".encode())
    assert errors == ["Invalid visible bitmap state received from device."]
    assert probe._bitmap_operation == ("status", "a" * 32, None)
    probe.close()
    app.processEvents()


def test_persisted_footer_is_bound_to_boot_id_and_validated(tmp_path):
    profile = home_profile()
    key, signature = bitmap_identity(profile, 1)
    footer = (FooterNavigationConfig("other", "target"), FooterNavigationConfig(
        button=Button("action", "Action", shortcut="Ctrl+A"),
    ))
    snapshot = BitmapSnapshot(profile.id, profile.pages[1].id, key, signature, "c" * 32, footer)
    path = tmp_path / "bitmap.json"
    save_bitmap_state(path, "a" * 32, [snapshot, None])
    assert load_bitmap_state(path, "a" * 32) == [snapshot, None]
    assert load_bitmap_state(path, "b" * 32) == [None, None]
    path.write_text('{"version":1,"boot_id":"bad","slots":[null,null]}', encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid"):
        load_bitmap_state(path, "a" * 32)


def test_bootstrap_initializes_both_slots_before_releasing_gate(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = BitmapBootProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"bitmap-boot-v1"})
    probe.bitmap_capability_seen = True
    footer = (FooterNavigationConfig(), FooterNavigationConfig())
    probe.footer_guard = FooterRevisionGuard(footer)
    probe.footer_guard.connect("session")
    probe.footer_guard.begin("c" * 32)
    assert probe.footer_guard.commit("session", "c" * 32)
    monkeypatch.setattr(probe, "prefetch_ready", lambda: True)
    transfers = []
    monkeypatch.setattr(probe, "begin_prefetch", lambda page, index, count, buttons:
                        transfers.append((page.id, index, count, buttons)))

    class Label:
        def setText(self, text):
            self.text = text

    class Window(QObject):
        def __init__(self):
            super().__init__()
            self.path = tmp_path / "profiles.json"
            self.profiles = [home_profile()]
            self.page_transfer_status = Label()

        def device_page_buttons(self, profile, index):
            return profile.buttons

        def notify_hidden_error(self, _message):
            pass

    window = Window()
    boot = BitmapBootstrap(window, probe)
    boot.timer.stop()
    boot.on_state(("d" * 32, ("-", "-", "-", "-"), True))
    assert not probe.bitmap_ready
    boot.advance()
    assert b"BITMAP_BEGIN" in port.writes[-1]
    probe.handle_line(f"DREAMPAD/1 BITMAP_BEGIN_OK {'a' * 32} 0".encode())
    assert transfers[0][0] == window.profiles[0].pages[1].id
    first = boot.slots[0]
    assert first is not None
    boot.on_prefetch_finished(False)
    boot.on_state(("d" * 32, (first.key, first.footer_revision, "-", "-"), True))
    assert not probe.bitmap_ready
    boot.advance()
    probe.handle_line(f"DREAMPAD/1 BITMAP_BEGIN_OK {'a' * 32} 1".encode())
    second = boot.slots[1]
    assert second is not None and transfers[1][0] == window.profiles[0].pages[2].id
    boot.on_prefetch_finished(False)
    boot.on_state(("d" * 32, (first.key, first.footer_revision, second.key, second.footer_revision), True))
    assert probe.bitmap_ready
    assert load_bitmap_state(boot.path, "d" * 32) == [first, second]
    probe.close()
    app.processEvents()


def test_full_bootstrap_transfers_and_rebinds_reordered_page(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = BitmapBootProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = PREFETCH_CAPABILITIES | {"bitmap-boot-v1"}
    probe.bitmap_capability_seen = True
    footer = (FooterNavigationConfig(), FooterNavigationConfig())
    probe.footer_guard = FooterRevisionGuard(footer)
    probe.footer_guard.connect("session")
    probe.footer_guard.begin("c" * 32)
    assert probe.footer_guard.commit("session", "c" * 32)
    monkeypatch.setattr(probe, "prefetch_ready", lambda: True)

    class Label:
        def setText(self, text):
            self.text = text

    class Window(QObject):
        def __init__(self):
            super().__init__()
            self.path = tmp_path / "profiles.json"
            self.profiles = [home_profile()]
            self.page_transfer_status = Label()
            self._displayed_page = None
            self.sent = []
            self.errors = []

        def device_page_buttons(self, profile, index):
            return profile.buttons

        def notify_hidden_error(self, message):
            self.errors.append(message)

        def send_profile_page(self, profile, index):
            self.sent.append((profile.pages[index].id, index))

    window = Window()
    boot = BitmapBootstrap(window, probe)
    boot.timer.stop()
    device = ["-", "-", "-", "-"]
    boot.on_state(("d" * 32, tuple(device), True))
    for slot in range(2):
        boot.advance()
        assert b"BITMAP_BEGIN" in port.writes[-1]
        probe.handle_line(f"DREAMPAD/1 BITMAP_BEGIN_OK {'a' * 32} {slot}".encode())
        assert b"PAGE_PREFETCH" in port.writes[-1], window.errors
        transfer, index = probe.pending_transfer
        prefix = f"DREAMPAD/1 {{}} {'a' * 32} {transfer}"
        probe.handle_line(prefix.format("PAGE_MISS").encode())
        while probe.expected_frame_ack is not None:
            probe.handle_line((prefix.format("PAGE_NEXT") + f" {probe.expected_frame_ack}").encode())
        assert not probe.pending_frames
        probe.handle_line((prefix.format("PAGE_OK") + f" {index}").encode())
        snapshot = boot.slots[slot]
        assert snapshot is not None
        device[slot * 2:slot * 2 + 2] = [snapshot.key, snapshot.footer_revision]
        boot.on_state(("d" * 32, tuple(device), True))
        assert probe.bitmap_ready == (slot == 1)

    profile = window.profiles[0]
    window._displayed_page = ("f" * 32, display_page_key(profile, 1), len(profile.pages))
    window.profiles[0] = replace(profile, pages=(profile.pages[2], profile.pages[0], profile.pages[1]))
    boot.advance()
    assert window.sent == [(profile.pages[1].id, 2)]

    # A new controller can restore actions only for the same running device.
    restarted = BitmapBootstrap(window, probe)
    restarted.timer.stop()
    restarted.on_state(("d" * 32, tuple(device), True))
    assert probe.bitmap_ready and restarted.slots == boot.slots
    restarted.on_state(("e" * 32, tuple(device), True))
    assert not probe.bitmap_ready
    assert "cannot be verified" in window.errors[-1]
    restarted.on_state(("e" * 32, ("-", "-", "-", "-"), True))
    restarted.retry_after = 0
    before = len(port.writes)

    def fail_save(*_args):
        raise OSError("disk unavailable")

    monkeypatch.setattr("dreampad.bitmap_bootstrap.save_bitmap_state", fail_save)
    restarted.advance()
    assert len(port.writes) == before
    assert not probe.bitmap_ready and "disk unavailable" in window.errors[-1]
    probe.close()
    app.processEvents()


def test_cached_footer_uses_saved_target_and_rejects_stale_or_missing_target(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    window = MainWindow(tmp_path / "profiles.json",
                        device_probe_factory=lambda parent: BitmapBootProbe(parent, port=port))
    window.timer.stop()
    window.auto_usb_timer.stop()
    window.bitmap_bootstrap.timer.stop()
    home = home_profile()
    target = Profile("target", "Target", (), pages=(
        Page("Old target", (None,) * PAGE_SIZE, id="old"),
        Page("New target", (None,) * PAGE_SIZE, id="new"),
    ))
    window.profiles = [home, target]
    window.refresh(0)
    key, signature = bitmap_identity(home, 1)
    saved = BitmapSnapshot(home.id, home.pages[1].id, key, signature, "c" * 32, (
        FooterNavigationConfig(target.id, "old"), FooterNavigationConfig(),
    ))
    window.bitmap_bootstrap.slots = [saved, None]
    window.device_probe.bitmap_ready = True
    window.footer_navigation = (FooterNavigationConfig(target.id, "new"), FooterNavigationConfig())
    window._displayed_page = ("a" * 32, display_page_key(home, 1), len(home.pages))
    sent = []

    def send_page(profile, index):
        sent.append((profile.id, index))
        window.device_probe.pending_transfer = ("b" * 32, index)

    monkeypatch.setattr(window, "send_profile_page", send_page)
    window.on_bitmap_footer_requested("a" * 32, "d" * 32, 0)
    assert not sent
    window.on_bitmap_footer_requested("a" * 32, "c" * 32, 0)
    assert sent == [("target", 0)]
    window.device_probe.pending_transfer = None
    window.profiles = [home]
    window.on_bitmap_footer_requested("a" * 32, "c" * 32, 0)
    assert sent == [("target", 0)]
    assert "unavailable" in window.page_transfer_status.text()
    window.close()
    app.processEvents()
