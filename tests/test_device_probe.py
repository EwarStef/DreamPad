import logging
import os
import json
import hashlib
from pathlib import Path
import subprocess
import sys
import zlib
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtSerialPort import QSerialPort
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from dreampad.device_probe import (
    DeviceInfo, DeviceMetrics, DeviceProbe, FooterButton, encode_footer_frames,
    encode_page_frames, page_cache_key,
)
from dreampad.computer_health import HealthSample
from dreampad.profiles import PAGE_SIZE, Button, Page, load


class FakePort(QSerialPort):
    def __init__(self):
        super().__init__()
        self.opened = False
        self.name = ""
        self.writes = []
        self.incoming = b""
        self.write_fails = False

    def setPortName(self, name):
        self.name = name

    def portName(self):
        return self.name

    def setBaudRate(self, _rate):
        return True

    def open(self, _mode):
        self.opened = True
        return True

    def isOpen(self):
        return self.opened

    def close(self):
        self.opened = False

    def write(self, data):
        self.writes.append(data)
        return -1 if self.write_fails else len(data)

    def readAll(self):
        data, self.incoming = self.incoming, b""
        return data

    def errorString(self):
        return "test error"

    def receive(self, data):
        self.incoming += data
        self.readyRead.emit()


def test_page_display_waits_for_transfer_and_acknowledgement():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"page-display-v1"})
    probe.pending_transfer = ("b" * 32, 0)
    probe.set_page_display("name")
    assert not port.writes
    probe.handle_line(f"DREAMPAD/1 PAGE_OK {'a' * 32} {'b' * 32} 0".encode())
    assert port.writes[-1] == f"DREAMPAD/1 PAGE_DISPLAY {'a' * 32} name\n".encode()
    probe.set_page_display("number")
    assert len(port.writes) == 1
    probe.handle_line(f"DREAMPAD/1 PAGE_DISPLAY_STATE {'b' * 32} name".encode())
    assert len(port.writes) == 1
    probe.handle_line(f"DREAMPAD/1 PAGE_DISPLAY_STATE {'a' * 32} name".encode())
    assert port.writes[-1] == f"DREAMPAD/1 PAGE_DISPLAY {'a' * 32} number\n".encode()
    probe.handle_line(f"DREAMPAD/1 PAGE_DISPLAY_STATE {'a' * 32} number".encode())
    assert probe.pending_page_display is None
    assert probe.synced_page_display == ("a" * 32, "number")
    probe.close()
    port.opened = True
    probe.connected = True
    probe.session_nonce = "c" * 32
    probe.capabilities = frozenset({"page-display-v1"})
    probe.sync_page_display()
    assert port.writes[-1] == f"DREAMPAD/1 PAGE_DISPLAY {'c' * 32} number\n".encode()
    probe.close()
    app.processEvents()


def test_page_display_unsupported_and_timeout_are_not_silent():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.set_page_display("both")
    assert not port.writes
    probe.capabilities = frozenset({"page-display-v1"})
    errors = []
    probe.page_display_error.connect(errors.append)
    probe.sync_page_display()
    nonce, mode, _ = probe.pending_page_display
    probe.pending_page_display = (nonce, mode, 0)
    probe.poll()
    assert errors == ["Device page display was not acknowledged."]
    assert probe.synced_page_display is None
    probe.close()
    app.processEvents()


def test_header_clock_size_waits_for_page_and_matching_ack_then_resyncs():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.set_header_clock_size("50")
    assert not port.writes
    probe.capabilities = frozenset({"header-clock-size-v1"})
    probe.pending_transfer = ("b" * 32, 0)
    probe.sync_header_clock_size()
    assert not port.writes
    probe.handle_line(f"DREAMPAD/1 PAGE_OK {'a' * 32} {'b' * 32} 0".encode())
    assert port.writes[-1] == f"DREAMPAD/1 HEADER_CLOCK_SIZE {'a' * 32} 50\n".encode()
    probe.set_header_clock_size("75")
    probe.handle_line(f"DREAMPAD/1 HEADER_CLOCK_SIZE_STATE {'b' * 32} 50".encode())
    assert len(port.writes) == 1
    probe.handle_line(f"DREAMPAD/1 HEADER_CLOCK_SIZE_STATE {'a' * 32} 50".encode())
    assert port.writes[-1] == f"DREAMPAD/1 HEADER_CLOCK_SIZE {'a' * 32} 75\n".encode()
    probe.handle_line(f"DREAMPAD/1 HEADER_CLOCK_SIZE_STATE {'a' * 32} 75".encode())
    assert probe.synced_header_clock_size == ("a" * 32, "75")
    probe.close()
    port.opened = True
    probe.connected = True
    probe.session_nonce = "c" * 32
    probe.capabilities = frozenset({"header-clock-size-v1"})
    probe.sync_header_clock_size()
    assert port.writes[-1] == f"DREAMPAD/1 HEADER_CLOCK_SIZE {'c' * 32} 75\n".encode()
    probe.close()
    app.processEvents()


def test_header_clock_size_timeout_and_invalid_value():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"header-clock-size-v1"})
    errors = []
    probe.header_clock_size_error.connect(errors.append)
    with pytest.raises(ValueError):
        probe.set_header_clock_size("90")
    probe.set_header_clock_size("100")
    probe.pending_header_clock_size = ("a" * 32, "100", 0)
    probe.poll()
    assert errors == ["Header clock size was not acknowledged."]
    assert probe.synced_header_clock_size is None
    probe.close()
    app.processEvents()


def test_header_clock_size_waits_for_footer_and_reports_write_failure():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"header-clock-size-v1"})
    probe.pending_footer_transfer = "b" * 32
    errors = []
    probe.header_clock_size_error.connect(errors.append)
    probe.set_header_clock_size("50")
    assert not port.writes
    port.write_fails = True
    probe.handle_line(f"DREAMPAD/1 FOOTER_OK {'a' * 32} {'b' * 32}".encode())
    assert not port.isOpen()
    assert errors == ["Device: header clock size synchronization failed: test error"]
    app.processEvents()


def test_header_clock_size_synchronizes_after_page_display_on_connect():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.set_header_clock_size("75")
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} "
                 "page-display-v1 header-clock-size-v1\n".encode())
    assert port.writes[-1] == f"DREAMPAD/1 PAGE_DISPLAY {nonce} both\n".encode()
    port.receive(f"DREAMPAD/1 PAGE_DISPLAY_STATE {nonce} both\n".encode())
    assert port.writes[-1] == f"DREAMPAD/1 HEADER_CLOCK_SIZE {nonce} 75\n".encode()
    probe.poll()
    assert probe.pending is None
    port.receive(f"DREAMPAD/1 HEADER_CLOCK_SIZE_STATE {nonce} 75\n".encode())
    assert probe.synced_header_clock_size == (nonce, "75")
    probe.close()
    app.processEvents()


def test_long_capability_reply_is_accepted_but_count_is_bounded():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.open("COM3")
    token = probe.pending.encode("ascii")
    caps = [f"capability-{number:02d}-v1".encode() for number in range(35)]
    caps.append(b"cache-pages-free-v1")
    line = b"DREAMPAD/1 CAPS " + token + b" " + b" ".join(caps) + b"\n"
    assert 512 < len(line) < 1024
    port.receive(b"DREAMPAD/1 PONG " + token + b"\n" + line[:500])
    port.receive(line[500:])
    assert probe.capabilities == frozenset(value.decode() for value in caps)
    probe.awaiting_capabilities = token.decode()
    probe.handle_line(b"DREAMPAD/1 CAPS " + token + b" " + b" ".join([b"x"] * 65))
    assert not probe.capabilities
    probe.close()
    app.processEvents()


def test_cached_page_key_changes_with_content_not_session():
    page = Page("Page", ("button",) + (None,) * (PAGE_SIZE - 1))
    button = Button("button", "Save")
    first = encode_page_frames("a" * 32, "b" * 32, 0, 1, page, (button,))
    second = encode_page_frames("c" * 32, "d" * 32, 0, 1, page, (button,))
    changed = encode_page_frames("a" * 32, "b" * 32, 0, 1, page, (replace(button, name="Open"),))
    assert page_cache_key(first) == page_cache_key(second)
    assert page_cache_key(first) != page_cache_key(changed)


def test_cached_page_key_tracks_layout_and_rendered_button_changes():
    page = Page("Page", ("button",) + (None,) * (PAGE_SIZE - 1))
    button = Button("button", "Save")

    def key(current_page, current_button, index=0, count=2):
        return page_cache_key(encode_page_frames(
            "a" * 32, "b" * 32, index, count, current_page, (current_button,),
        ))

    original = key(page, button)
    assert key(page, replace(button, color="#FF0000")) != original
    assert key(replace(page, slots=(None, "button") + (None,) * (PAGE_SIZE - 2)), button) != original
    assert key(page, button, index=1) != original
    assert key(page, button, count=3) != original


def test_cached_page_key_tracks_changed_icon_contents_at_same_path(tmp_path):
    app = QApplication.instance() or QApplication([])
    path = tmp_path / "icon.png"
    image = QImage(72, 72, QImage.Format.Format_RGB32)
    image.fill(QColor("red"))
    assert image.save(str(path), "PNG")
    page = Page("Page", ("button",) + (None,) * (PAGE_SIZE - 1))
    button = Button("button", "", icon="icon.png")

    def key():
        return page_cache_key(encode_page_frames(
            "a" * 32, "b" * 32, 0, 1, page, (button,), icon_base=tmp_path,
            fast_icons=True, cache_icons=True, fast_reference=True,
        ))

    red = key()
    image.fill(QColor("blue"))
    assert image.save(str(path), "PNG")
    assert key() != red
    app.processEvents()


def test_action_changes_invalidate_display_identity_even_if_pixels_match():
    from dreampad.app import display_page_key
    from dreampad.profiles import Profile

    page = Page("Page", ("button",) + (None,) * (PAGE_SIZE - 1))
    button = Button("button", "Save", shortcut="Ctrl+S")
    profile = Profile("profile", "CAD", (), (button,), (page,))
    changed = replace(profile, buttons=(replace(button, shortcut="Ctrl+P"),))
    first = encode_page_frames("a" * 32, "b" * 32, 0, 1, page, profile.buttons)
    second = encode_page_frames("a" * 32, "c" * 32, 0, 1, page, changed.buttons)
    assert page_cache_key(first) == page_cache_key(second)
    assert display_page_key(profile, 0) != display_page_key(changed, 0)


def test_footer_navigation_transfer_acknowledges_each_frame_and_uses_selected_icons():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"footer-nav-v1"})
    icon_base = Path(__file__).parent.parent / "desktop" / "dreampad"
    buttons = (
        FooterButton("FreeCAD / Model", "dreampad:color-picker", True),
        FooterButton("Set target", "", False),
    )
    probe.icon_base = icon_base
    probe.set_footer_navigation(buttons)
    transfer = probe.pending_footer_transfer
    assert transfer is not None
    assert b" FOOTER_BEGIN " in port.writes[0]
    assert any(b" FOOTER_ICON " in frame for frame in probe.pending_footer_frames)
    assert any(b" FOOTER_BUTTON " in frame and b"1 0 1 1 " in frame
               for frame in probe.pending_footer_frames)

    while probe.pending_footer_frames:
        sequence = probe.pending_footer_sequence
        assert sequence is not None
        probe.handle_line(f"DREAMPAD/1 FOOTER_NEXT {'a' * 32} {transfer} {sequence}".encode())
    assert port.writes[-1].startswith(b"DREAMPAD/1 FOOTER_COMMIT ")
    assert probe.pending_footer_sequence is None
    probe.handle_line(f"DREAMPAD/1 FOOTER_OK {'a' * 32} {transfer}".encode())
    assert probe.pending_footer_transfer is None
    assert probe.synced_footer == ("a" * 32, buttons)

    requests = []
    probe.footer_requested.connect(lambda token, slot: requests.append((token, slot)))
    probe.handle_line(f"DREAMPAD/1 FOOTER_PRESS {'a' * 32} {'b' * 32} 1".encode())
    assert requests == [("b" * 32, 1)]
    probe.close()
    app.processEvents()


def test_footer_transfer_does_not_expire_capabilities_while_device_responds(monkeypatch):
    app = QApplication.instance() or QApplication([])
    clock = [10.0]
    monkeypatch.setattr("dreampad.device_probe.time.monotonic", lambda: clock[0])
    port = FakePort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"footer-nav-v1", "page-prefetch-v1"})
    probe.capabilities_at = 5.0
    buttons = (FooterButton("CAD", enabled=True), FooterButton())
    probe.set_footer_navigation(buttons)
    transfer = probe.pending_footer_transfer
    assert transfer is not None
    probe.poll()
    assert "page-prefetch-v1" in probe.capabilities
    probe.handle_line(f"DREAMPAD/1 FOOTER_OK {'a' * 32} {'f' * 32}".encode())
    assert probe.capabilities_at == 5.0
    while probe.pending_footer_frames:
        probe.handle_line(
            f"DREAMPAD/1 FOOTER_NEXT {'a' * 32} {transfer} {probe.pending_footer_sequence}".encode()
        )
    probe.handle_line(f"DREAMPAD/1 FOOTER_OK {'a' * 32} {transfer}".encode())
    assert probe.capabilities_at == 10.0
    probe.poll()
    assert "page-prefetch-v1" in probe.capabilities
    probe.close()
    app.processEvents()


def test_footer_transfer_timeout_still_expires_stale_capabilities(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr("dreampad.device_probe.time.monotonic", lambda: 10.0)
    port = FakePort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"footer-nav-v1", "page-prefetch-v1"})
    probe.capabilities_at = 5.0
    probe.set_footer_navigation((FooterButton("CAD", enabled=True), FooterButton()))
    probe.footer_transfer_deadline = 10.0
    errors = []
    probe.page_send_error.connect(errors.append)
    probe.poll()
    assert probe.pending_footer_transfer is None
    assert any("timed out" in error for error in errors)
    probe.poll()
    assert not probe.capabilities
    probe.close()
    app.processEvents()


def test_footer_navigation_rejects_bad_icon_and_label_data():
    with pytest.raises(ValueError, match="labels"):
        encode_footer_frames("a" * 32, "b" * 32, (
            FooterButton("x" * 65, enabled=True), FooterButton("Set target"),
        ))
    with pytest.raises(ValueError, match="icon"):
        encode_footer_frames("a" * 32, "b" * 32, (
            FooterButton("FreeCAD", "missing.png", True), FooterButton("Set target"),
        ))


def test_footer_state_avoids_retransfer_and_recovers_after_device_restart():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    buttons = (FooterButton("CAD", enabled=True), FooterButton("Web", enabled=True))
    probe.set_footer_navigation(buttons)
    probe.open("COM3")
    nonce = probe.pending
    caps = "page-v1 grid-20-v1 footer-nav-v1 footer-state-v1"
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} {caps}\n".encode())
    assert probe.pending_footer_transfer is None
    port.receive(f"DREAMPAD/1 FOOTER_STATE {nonce} -\n".encode())
    transfer = probe.pending_footer_transfer
    assert transfer is not None
    while probe.pending_footer_frames:
        probe.handle_line(f"DREAMPAD/1 FOOTER_NEXT {nonce} {transfer} {probe.pending_footer_sequence}".encode())
    probe.handle_line(f"DREAMPAD/1 FOOTER_OK {nonce} {transfer}".encode())
    assert probe.footer_cache_token == (transfer, buttons)

    probe.poll()
    next_nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {next_nonce}\nDREAMPAD/1 CAPS {next_nonce} {caps}\n".encode())
    port.receive(f"DREAMPAD/1 FOOTER_STATE {nonce} {transfer}\n".encode())
    assert probe.awaiting_footer_state is not None
    port.receive(f"DREAMPAD/1 FOOTER_STATE {next_nonce} {transfer}\n".encode())
    assert probe.synced_footer == (next_nonce, buttons)
    assert probe.pending_footer_transfer is None

    probe.poll()
    edit_nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {edit_nonce}\nDREAMPAD/1 CAPS {edit_nonce} {caps}\n".encode())
    probe.set_footer_navigation((FooterButton("Changed", enabled=True), buttons[1]))
    port.receive(f"DREAMPAD/1 FOOTER_STATE {edit_nonce} {transfer}\n".encode())
    edited_transfer = probe.pending_footer_transfer
    assert edited_transfer is not None
    while probe.pending_footer_frames:
        probe.handle_line(f"DREAMPAD/1 FOOTER_NEXT {edit_nonce} {edited_transfer} {probe.pending_footer_sequence}".encode())
    probe.handle_line(f"DREAMPAD/1 FOOTER_OK {edit_nonce} {edited_transfer}".encode())

    probe.poll()
    reboot_nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {reboot_nonce}\nDREAMPAD/1 CAPS {reboot_nonce} {caps}\n".encode())
    port.receive(f"DREAMPAD/1 FOOTER_STATE {reboot_nonce} -\n".encode())
    assert probe.pending_footer_transfer is not None
    probe.close()
    app.processEvents()


def test_footer_state_does_not_block_page_and_timeout_resends(monkeypatch):
    app = QApplication.instance() or QApplication([])
    clock = [10.0]
    monkeypatch.setattr("dreampad.device_probe.time.monotonic", lambda: clock[0])
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.set_footer_navigation((FooterButton("CAD", enabled=True), FooterButton()))
    statuses = []
    probe.status_changed.connect(statuses.append)
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 footer-nav-v1 footer-state-v1\n".encode())
    probe.send_page(Page("CAD", (None,) * PAGE_SIZE), 0, 1, ())
    assert probe.pending_transfer is not None and probe.deferred_page is None
    assert port.writes[-1].startswith(b"DREAMPAD/1 PAGE_BEGIN ")
    transfer = probe.pending_transfer[0]
    clock[0] += 4
    probe.poll()
    assert any("footer state was not acknowledged" in status for status in statuses)
    assert probe.pending_footer_transfer is None
    while probe.pending_frames:
        probe.send_next_frame()
    probe.page_sent.connect(lambda _: probe.sync_footer_navigation())
    probe.handle_line(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0".encode())
    assert probe.pending_footer_transfer is not None
    probe.close()
    app.processEvents()


def test_reconnect_waits_for_footer_before_sending_page(monkeypatch):
    app = QApplication.instance() or QApplication([])
    clock = [10.0]
    monkeypatch.setattr("dreampad.device_probe.time.monotonic", lambda: clock[0])
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.next_frame_sequence = 17
    page = Page("CAD", (None,) * PAGE_SIZE)

    def on_capabilities(capabilities):
        if "footer-nav-v1" in capabilities:
            probe.set_footer_navigation((FooterButton("CAD", enabled=True), FooterButton("Other", enabled=True)))
            probe.send_page(page, 0, 1, ())

    probe.capabilities_changed.connect(on_capabilities)
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 page-flow-v1 footer-nav-v1\n".encode())
    footer_transfer = probe.pending_footer_transfer
    assert footer_transfer is not None
    assert probe.deferred_page is not None
    assert not any(b" PAGE_BEGIN " in frame for frame in port.writes)

    while probe.pending_footer_frames:
        clock[0] += 7
        probe.poll()
        assert probe.deferred_page is not None
        sequence = probe.pending_footer_sequence
        assert sequence is not None
        probe.handle_line(f"DREAMPAD/1 FOOTER_NEXT {nonce} {footer_transfer} {sequence}".encode())
    probe.handle_line(f"DREAMPAD/1 FOOTER_OK {nonce} {footer_transfer}".encode())
    assert probe.deferred_page is None
    assert port.writes[-1].startswith(b"DREAMPAD/1 PAGE_BEGIN ")
    assert probe.expected_frame_ack == 0
    transfer = probe.pending_transfer[0]
    while probe.expected_frame_ack is not None:
        probe.handle_line(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer} {probe.expected_frame_ack}".encode())
    probe.handle_line(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0".encode())
    assert probe.pending_transfer is None
    probe.close()
    app.processEvents()


def test_footer_write_failure_cancels_waiting_page():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"page-v1", "grid-20-v1", "footer-nav-v1"})
    errors = []
    probe.page_send_error.connect(errors.append)
    probe.set_footer_navigation((FooterButton("CAD", enabled=True), FooterButton()))
    transfer = probe.pending_footer_transfer
    sequence = probe.pending_footer_sequence
    probe.send_page(Page("CAD", (None,) * PAGE_SIZE), 0, 1, ())
    assert probe.deferred_page is not None
    port.write_fails = True
    probe.handle_line(f"DREAMPAD/1 FOOTER_NEXT {'a' * 32} {transfer} {sequence}".encode())
    assert probe.deferred_page is None
    assert probe.pending_transfer is None
    assert errors == ["USB footer navigation transfer failed: test error"]
    probe.close()
    app.processEvents()


@pytest.mark.parametrize("hit", [True, False])
def test_usb_page_cache_hit_and_miss_preserve_transaction(hit, caplog):
    caplog.set_level(logging.INFO, logger="dreampad.device_probe")
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"page-v1", "grid-20-v1", "page-flow-v1", "icon-bulk-v1", "icon-cache-v2", "page-cache-v1"})
    page = Page("Page", ("button",) + (None,) * (PAGE_SIZE - 1))
    probe.send_page(page, 0, 1, (Button("button", "Save"),))
    transfer = probe.pending_transfer[0]
    assert len(port.writes) == 1 and b" PAGE_LOAD " in port.writes[0]
    probe.handle_line(f"DREAMPAD/1 PAGE_OK {'a' * 32} {transfer} 0".encode())
    assert probe.pending_transfer is not None
    probe.handle_line(f"DREAMPAD/1 PAGE_{'HIT' if hit else 'MISS'} {'a' * 32} {transfer}".encode())
    assert any(
        f"event=page_cache result={'hit' if hit else 'miss'}" in record.getMessage()
        and "query_roundtrip_us=" in record.getMessage()
        for record in caplog.records
    )
    if hit:
        assert not probe.pending_frames
        probe.handle_line(f"DREAMPAD/1 PAGE_OK {'a' * 32} {transfer} 0".encode())
        assert probe.pending_transfer is None
        assert sum(b" PAGE_" in frame for frame in port.writes) == 1
        assert any("event=page_complete cache=hit" in record.getMessage() for record in caplog.records)
    else:
        assert b" PAGE_BEGIN " in port.writes[-1]
        assert probe.expected_frame_ack == 0
    probe.close()
    app.processEvents()


def test_device_page_request_logs_callback_duration(tmp_path, caplog):
    from dreampad.app import MainWindow

    caplog.set_level(logging.INFO, logger="dreampad.app")
    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.on_device_page_requested("a" * 32, 1)
    assert any(
        "event=page_request_callback" in record.getMessage()
        and "duration_us=" in record.getMessage()
        for record in caplog.records
    )
    window.close()
    app.processEvents()


def test_implicit_default_icons_are_sent_on_capable_firmware(tmp_path):
    from dreampad.app import MainWindow
    from dreampad.profiles import DEFAULT_ACTION_ICONS, Profile

    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    link = Button("link", "CAD", action_type="navigate", target_profile_id="p", target_page_id="page")
    profile = Profile("p", "CAD", (), (link,))
    window.device_probe.capabilities = frozenset({"icon-raw-v1", "icon-fit-v1", "page-flow-v1"})
    buttons = window.device_page_buttons(profile, 0)
    assert buttons[0].icon == DEFAULT_ACTION_ICONS["navigate"] and link.icon == ""
    frames = encode_page_frames("a" * 32, "b" * 32, 0, 1, profile.pages[0], buttons)
    assert frames[1].split()[-1].startswith(b"I")
    window.device_probe.capabilities = frozenset({"page-v1", "grid-20-v1"})
    assert window.device_page_buttons(profile, 0)[0].icon == ""
    window.close()
    app.processEvents()


def test_system_keyboard_action_uses_gated_background_execution(tmp_path, monkeypatch):
    from dreampad.app import MainWindow, display_page_key

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    button = Button("light", "Brightness", shortcut="BrightnessUp")
    page = Page("Page", ("light",) + (None,) * (PAGE_SIZE - 1))
    profile = replace(window.profiles[1], buttons=(button,), pages=(page,))
    window.profiles[1] = profile
    window._displayed_page = ("a" * 32, display_page_key(profile, 0), 1)
    port.opened = True
    window.device_probe.connected = True
    window.device_probe.capabilities = frozenset({"tile-press-v1"})
    started = []

    class Pool:
        def start(self, job):
            started.append(job)

    monkeypatch.setattr("dreampad.app.QThreadPool.globalInstance", lambda: Pool())
    window.on_device_tile_pressed("a" * 32, 0)
    assert not started
    window.enable_actions.setChecked(True)
    window.on_device_tile_pressed("a" * 32, 0)
    assert len(started) == 1 and started[0].shortcut == "BrightnessUp"
    window.on_device_tile_pressed("a" * 32, 0)
    assert len(started) == 1 and "already running" in window.button_event_status.text()
    window.on_system_key_finished("", "display unsupported")
    assert "display unsupported" in window.button_event_status.text()
    window.on_device_tile_pressed("a" * 32, 0)
    assert len(started) == 2
    window.on_system_key_finished("Brightness updated.", "")
    assert "Brightness updated" in window.button_event_status.text()
    window.close()
    app.processEvents()


def test_navigation_buttons_override_auto_until_foreground_changes(tmp_path, monkeypatch):
    from dreampad.app import MainWindow, display_page_key

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    executable = ["freecad.exe"]
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: executable[0])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    source, target = window.profiles[1:3]
    source_page = Page("Source", ("go",) + (None,) * (PAGE_SIZE - 1))
    target_page = Page("Target", ("danger", "back") + (None,) * (PAGE_SIZE - 2))
    next_page = Page("More", (None,) * PAGE_SIZE)
    go = Button("go", "Go", action_type="navigate", target_profile_id=target.id, target_page_id=target_page.id)
    back = Button("back", "Back", action_type="navigate", target_profile_id=source.id, target_page_id=source_page.id)
    danger = Button("danger", "Danger", shortcut="Ctrl+A")
    source = replace(source, buttons=(go,), pages=(source_page,))
    target = replace(target, buttons=(danger, back), pages=(target_page, next_page))
    window.profiles[1:3] = [source, target]
    window.update_foreground()
    port.opened = True
    probe = window.device_probe
    probe.connected = True
    probe.capabilities = frozenset({"page-v1", "grid-20-v1", "tile-press-v1", "page-nav-v1"})
    window.send_page_button.setEnabled(True)
    window._displayed_page = ("a" * 32, display_page_key(source, 0), 1)
    sent = []

    def send_page(page, index, count, buttons, **_kwargs):
        sent.append((page, index, count, buttons))
        probe.pending_transfer = (f"{len(sent):032x}", index)

    monkeypatch.setattr(probe, "send_page", send_page)
    window.on_device_tile_pressed("a" * 32, 0)
    assert sent[-1][0].id == target_page.id
    assert not window.enable_actions.isChecked()
    probe.pending_transfer = None
    window.on_page_sent("sent")
    window.update_foreground()
    assert len(sent) == 1
    window.enable_actions.setChecked(True)
    executed = []
    monkeypatch.setattr("dreampad.app.send_shortcut", executed.append)
    window.on_device_tile_pressed(f"{1:032x}", 0)
    assert not executed and "not active" in window.button_event_status.text()
    window.on_device_page_requested(f"{1:032x}", 1)
    assert sent[-1][0].id == next_page.id
    probe.pending_transfer = None
    window.on_page_sent("sent")
    window.on_device_page_requested(f"{2:032x}", 0)
    probe.pending_transfer = None
    window.on_page_sent("sent")
    window.on_device_tile_pressed(f"{3:032x}", 1)
    assert sent[-1][0].id == source_page.id
    probe.pending_transfer = None
    window.on_page_sent("sent")
    executable[0] = "kicad.exe"
    window.update_foreground()
    assert window._navigation_override is None
    assert sent[-1][0].id == target_page.id
    probe.pending_transfer = None
    window.close()
    app.processEvents()


def test_navigation_rejects_missing_disabled_and_stale_targets_in_manual_mode(tmp_path, monkeypatch):
    from dreampad.app import MainWindow, display_page_key

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    source, target = window.profiles[1:3]
    target_page = Page("Target", (None,) * PAGE_SIZE)
    other_page = Page("Other", (None,) * PAGE_SIZE)
    link = Button("go", "Go", action_type="navigate", target_profile_id=target.id, target_page_id=target_page.id)
    source = replace(source, buttons=(link,), pages=(Page("Source", ("go",) + (None,) * (PAGE_SIZE - 1)),))
    target = replace(target, pages=(target_page, other_page))
    window.profiles[1:3] = [source, target]
    window.list.setCurrentRow(1)
    port.opened = True
    probe = window.device_probe
    probe.connected = True
    probe.capabilities = frozenset({"page-v1", "grid-20-v1", "tile-press-v1"})
    window.send_page_button.setEnabled(True)
    window._displayed_page = ("a" * 32, display_page_key(source, 0), 1)
    sent = []
    monkeypatch.setattr(probe, "send_page", lambda page, *_args, **_kwargs: sent.append(page.id))
    window.profiles[2] = replace(target, enabled=False)
    window.on_device_tile_pressed("a" * 32, 0)
    assert "disabled" in window.button_event_status.text() and not sent
    window.profiles[2] = replace(target, pages=(other_page,))
    window.on_device_tile_pressed("a" * 32, 0)
    assert "no longer exists" in window.button_event_status.text() and not sent
    window.profiles[2] = replace(target, pages=(other_page, replace(target_page, name="Renamed")))
    window.profiles[1] = replace(source, buttons=(replace(link, target_page_id=other_page.id),))
    window.on_device_tile_pressed("a" * 32, 0)
    assert "profile changed" in window.button_event_status.text() and not sent
    window.profiles[1] = source
    window.name.setText("Unsaved")
    window.on_device_tile_pressed("a" * 32, 0)
    assert "save or restore" in window.button_event_status.text() and not sent
    window.name.setText(source.name)
    window.on_device_tile_pressed("a" * 32, 0)
    assert sent == [target_page.id]
    assert window.list.currentRow() == 2 and window.page_selector.currentIndex() == 1
    window.close()
    app.processEvents()


def test_probe_accepts_only_matching_reply_amid_logs_and_partial_reads():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    statuses = []
    probe.status_changed.connect(statuses.append)
    probe.open("COM3")
    token = probe.pending.encode("ascii")
    port.receive(b"log output\nDREAMPAD/1 PONG " + b"0" * 32 + b"\nDREAMPAD/1 PONG " + token[:8])
    assert not probe.connected
    port.receive(token[8:] + b"\r\n")
    assert probe.connected and probe.pending is None
    assert statuses[-1] == "Device: USB probe responding on COM3"
    probe.close()
    app.processEvents()


def test_probe_captures_firmware_timing_lines_and_keeps_protocol_working():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    captured = []
    probe.firmware_timing_line.connect(captured.append)
    probe.open("COM3")
    token = probe.pending.encode("ascii")
    render_line = b"I (100) main: Page render: refresh_us=42"
    page_line = b"I (101) main: PAGE_DIAG cache=miss transfer_us=84"
    navigation_line = b"I (102) main: NAV_TIMING index=0 cache=miss"
    source_line = b"I (102) main: NAV_SOURCE_TIMING index=0 requested=10 active=11 copied=12 vsync=13"
    done_line = b"I (103) main: NAV_TIMING_DUMP_DONE count=1"
    touch_buffer_line = b"I (104) main: TOUCH_LATENCY_BUFFER count=1 dropped=0 reset_reason=3"
    touch_line = b"I (105) main: TOUCH_LATENCY index=0 detected_us=42"
    read_line = b"I (106) main: TOUCH_READ_TRACE index=0 read_start=40 read_end=42"
    irq_buffer_line = b"I (107) main: TOUCH_IRQ_BUFFER count=1 overwritten=0 clock=us32"
    irq_line = b"I (108) main: TOUCH_IRQ sequence=1 time_us32=39"
    memory_line = (b"I (109) main: MEMORY_STATUS region=psram total=8388608 free=900000 "
                   b"minimum_free=850000 largest_free=700000 stage=page_hit time_us=10000")
    lvgl_memory_line = (b"I (109) main: MEMORY_STATUS region=lvgl total=131072 free=50000 "
                        b"largest_free=40000 maximum_used=81072 fragmentation_pct=20 stage=ready time_us=10001")
    memory_buffer_line = b"I (110) main: MEMORY_STATUS_BUFFER startup=4 activity=16 overwritten=3"
    watchdog_line = b"E (111) task_wdt: Task watchdog got triggered."
    watchdog_task_line = b"E (112) task_wdt:  - IDLE0 (CPU 0)"

    port.receive(
        render_line + b"\n" + page_line + b"\n" + navigation_line + b"\n" + source_line + b"\n" + done_line
        + b"\n" + touch_buffer_line + b"\n" + touch_line + b"\n" + read_line
        + b"\n" + irq_buffer_line + b"\n" + irq_line + b"\n" + memory_line + b"\n" + lvgl_memory_line
        + b"\n" + memory_buffer_line + b"\n" + watchdog_line + b"\n" + watchdog_task_line
        + b"\nDREAMPAD/1 PONG " + token + b"\n"
    )

    assert captured == [
        render_line.decode(), page_line.decode(), navigation_line.decode(), source_line.decode(), done_line.decode(),
        touch_buffer_line.decode(), touch_line.decode(), read_line.decode(),
        irq_buffer_line.decode(), irq_line.decode(), memory_line.decode(), lvgl_memory_line.decode(),
        memory_buffer_line.decode(), watchdog_line.decode(), watchdog_task_line.decode(),
    ]
    assert probe.connected
    probe.close()
    app.processEvents()


def test_probe_requests_firmware_timing_dump_only_when_connected():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    statuses = []
    probe.status_changed.connect(statuses.append)

    assert not probe.request_firmware_timing_dump()
    assert not port.writes
    assert statuses[-1] == "Device: connect before requesting firmware timing data."

    port.opened = True
    probe.connected = True
    assert probe.request_firmware_timing_dump()
    assert port.writes == [b"DREAMPAD/1 TOUCH_LATENCY_DUMP\n"]

    port.write_fails = True
    assert not probe.request_firmware_timing_dump()
    assert "test error" in statuses[-1]
    probe.close()
    app.processEvents()


def dump_reply(kind, fields, payload=None):
    canonical = kind.encode() + b" " + fields.encode()
    if payload is not None:
        canonical += b" " + payload
    crc = f"{zlib.crc32(canonical):08X}"
    suffix = f" {payload.hex()}" if payload is not None else ""
    return f"DREAMPAD/1 DUMP_{kind} {fields} {crc}{suffix}".encode()


def test_chunked_dump_requires_final_confirmation_and_keeps_legacy_capture():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.capabilities = frozenset({"diagnostic-dump-v2"})
    lines, statuses = [], []
    probe.firmware_timing_line.connect(lines.append)
    probe.firmware_dump_status.connect(lambda status, reason: statuses.append((status, reason)))

    assert probe.request_firmware_timing_dump()
    token = port.writes[-1].decode().split()[-1]
    port.receive(dump_reply("META", f"{token} 1") + b"\n")
    assert port.writes[-1] == f"DREAMPAD/1 DUMP_GET {token} 0 0\n".encode()
    port.receive(dump_reply("PART", f"{token} 0 0 1", b"TOUCH_LATENCY_BUFFER count=0") + b"\n")
    assert lines == ["TOUCH_LATENCY_BUFFER count=0"]
    assert statuses[-1][0] == "receiving"
    assert port.writes[-1] == f"DREAMPAD/1 DUMP_FINISH {token}\n".encode()
    port.receive(dump_reply("END", token) + b"\n")
    assert statuses[-1] == ("complete", "")
    probe.close()
    app.processEvents()


def test_chunked_dump_defers_commands_during_page_transfer_and_preserves_partial(monkeypatch):
    app = QApplication.instance() or QApplication([])
    clock = [10.0]
    monkeypatch.setattr("dreampad.device_probe.time.monotonic", lambda: clock[0])
    port = FakePort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.capabilities = frozenset({"diagnostic-dump-v2"})
    lines, statuses = [], []
    probe.firmware_timing_line.connect(lines.append)
    probe.firmware_dump_status.connect(lambda status, reason: statuses.append((status, reason)))
    probe.pending_transfer = ("b" * 32, 0)
    assert probe.request_firmware_timing_dump()
    assert not port.writes
    clock[0] = 100.0
    probe._diagnostic_dump_tick()
    assert not port.writes
    probe.pending_transfer = None
    probe._diagnostic_dump_tick()
    token = port.writes[-1].decode().split()[-1]
    port.receive(dump_reply("META", f"{token} 1") + b"\n")
    port.receive(dump_reply("PART", f"{token} 0 0 2", b"prefix") + b"\n")
    probe.close()
    assert statuses[-1][0] == "incomplete"
    assert "disconnect" in statuses[-1][1]
    assert any("707265666978" in line for line in lines)
    app.processEvents()


def test_chunked_dump_reports_write_failure():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    port.write_fails = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.capabilities = frozenset({"diagnostic-dump-v2"})
    statuses = []
    probe.firmware_dump_status.connect(lambda status, reason: statuses.append((status, reason)))
    assert not probe.request_firmware_timing_dump()
    assert statuses[-1][0] == "incomplete"
    assert "test error" in statuses[-1][1]
    assert not port.isOpen()
    probe.close()
    app.processEvents()


def test_chunked_dump_timeout_reports_failure_after_three_retries(monkeypatch):
    app = QApplication.instance() or QApplication([])
    clock = [0.0]
    monkeypatch.setattr("dreampad.device_probe.time.monotonic", lambda: clock[0])
    port = FakePort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.capabilities = frozenset({"diagnostic-dump-v2"})
    statuses = []
    probe.firmware_dump_status.connect(lambda status, reason: statuses.append((status, reason)))
    assert probe.request_firmware_timing_dump()
    for now in (2, 4, 6, 8):
        clock[0] = now
        probe._diagnostic_dump_tick()
    assert len(port.writes) == 4
    assert len(set(port.writes)) == 1
    assert statuses[-1][0] == "incomplete"
    assert "retry limit" in statuses[-1][1]
    probe.close()
    app.processEvents()


def test_chunked_dump_recovers_lost_and_corrupt_frames_and_final_confirmation(monkeypatch):
    app = QApplication.instance() or QApplication([])
    clock = [0.0]
    monkeypatch.setattr("dreampad.device_probe.time.monotonic", lambda: clock[0])
    port = FakePort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.capabilities = frozenset({"diagnostic-dump-v2"})
    lines, statuses = [], []
    probe.firmware_timing_line.connect(lines.append)
    probe.firmware_dump_status.connect(lambda status, reason: statuses.append((status, reason)))
    assert probe.request_firmware_timing_dump()
    opening = port.writes[-1]
    token = opening.decode().split()[-1]
    clock[0] = 2
    probe._diagnostic_dump_tick()
    assert port.writes[-1] == opening
    port.receive(dump_reply("META", f"{token} 1") + b"\n")
    get = port.writes[-1]
    part = dump_reply("PART", f"{token} 0 0 1", b"record")
    damaged = part[:-1] + (b"0" if part[-1:] != b"0" else b"1")
    port.receive(damaged + b"\n")
    assert lines == []
    clock[0] = 4
    probe._diagnostic_dump_tick()
    assert port.writes[-1] == get
    port.receive(part + b"\n" + part + b"\n")
    finish = f"DREAMPAD/1 DUMP_FINISH {token}\n".encode()
    assert port.writes[-1] == finish
    assert lines == ["record"]
    assert statuses[-1][0] == "receiving"
    clock[0] = 6
    probe._diagnostic_dump_tick()
    assert port.writes[-1] == finish
    port.receive(dump_reply("END", token) + b"\n")
    assert statuses[-1] == ("complete", "")
    probe.close()
    app.processEvents()


def test_chunked_dump_defers_next_request_until_page_finishes(monkeypatch):
    app = QApplication.instance() or QApplication([])
    clock = [0.0]
    monkeypatch.setattr("dreampad.device_probe.time.monotonic", lambda: clock[0])
    port = FakePort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.capabilities = frozenset({"diagnostic-dump-v2"})
    assert probe.request_firmware_timing_dump()
    token = port.writes[-1].decode().split()[-1]
    probe.pending_transfer = ("b" * 32, 0)
    port.receive(dump_reply("META", f"{token} 1") + b"\n")
    assert len(port.writes) == 1
    clock[0] = 100
    probe._diagnostic_dump_tick()
    assert len(port.writes) == 1
    probe.pending_transfer = None
    probe._diagnostic_dump_tick()
    assert port.writes[-1] == f"DREAMPAD/1 DUMP_GET {token} 0 0\n".encode()
    probe._diagnostic_dump_tick()
    assert len(port.writes) == 2
    probe.close()
    app.processEvents()


def test_chunked_dump_handles_synchronous_serial_error_once():
    app = QApplication.instance() or QApplication([])

    class ErrorPort(FakePort):
        def write(self, data):
            self.writes.append(data)
            self.errorOccurred.emit(QSerialPort.SerialPortError.ResourceError)
            return -1

    port = ErrorPort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.capabilities = frozenset({"diagnostic-dump-v2"})
    statuses = []
    probe.firmware_dump_status.connect(lambda status, reason: statuses.append((status, reason)))
    assert not probe.request_firmware_timing_dump()
    assert [status for status, _ in statuses] == ["receiving", "incomplete"]
    assert not port.isOpen()
    probe.close()
    app.processEvents()


def test_chunked_dump_disconnect_during_record_callback_is_reported_once():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.capabilities = frozenset({"diagnostic-dump-v2"})
    statuses = []
    probe.firmware_dump_status.connect(lambda status, reason: statuses.append((status, reason)))
    probe.firmware_timing_line.connect(lambda _line: probe.close())
    assert probe.request_firmware_timing_dump()
    token = port.writes[-1].decode().split()[-1]
    port.receive(dump_reply("META", f"{token} 1") + b"\n")
    port.receive(dump_reply("PART", f"{token} 0 0 1", b"record") + b"\n")
    assert [status for status, _ in statuses] == ["receiving", "incomplete"]
    app.processEvents()


def test_probe_reports_oversized_lines_and_recovers_for_the_next_line():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    captured = []
    probe.firmware_timing_line.connect(captured.append)

    port.receive(b"NAV_TIMING index=0 " + b"x" * 1024 + b"\nNAV_TIMING_DUMP_DONE count=1\n")

    assert captured == [
        "FIRMWARE_TIMING_OVERFLOW: serial line exceeded 1024 bytes and was discarded",
        "NAV_TIMING_DUMP_DONE count=1",
    ]
    probe.close()
    app.processEvents()


def test_probe_discards_oversized_lines_and_times_out(monkeypatch):
    app = QApplication.instance() or QApplication([])
    clock = [10.0]
    monkeypatch.setattr("dreampad.device_probe.time.monotonic", lambda: clock[0])
    port = FakePort()
    probe = DeviceProbe(port=port)
    statuses = []
    probe.status_changed.connect(statuses.append)
    probe.open("COM3")
    token = probe.pending.encode("ascii")
    port.receive(b"x" * 1025 + b"DREAMPAD/1 PONG " + token + b"\n")
    assert not probe.connected
    clock[0] += 3
    probe.poll()
    assert not port.isOpen()
    assert "no USB probe response" in statuses[-1]
    app.processEvents()


def test_probe_reports_write_and_serial_errors():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    statuses = []
    probe.status_changed.connect(statuses.append)
    port.write_fails = True
    probe.open("COM3")
    assert not port.isOpen() and "write failed" in statuses[-1]
    port.write_fails = False
    probe.open("COM3")
    port.errorOccurred.emit(QSerialPort.SerialPortError.ResourceError)
    assert not port.isOpen() and "USB error" in statuses[-1]
    app.processEvents()


def test_telemetry_matches_pong_and_clears_on_disconnect():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    measurements = []
    probe.metrics_changed.connect(measurements.append)
    probe.open("COM3")
    token = probe.pending.encode("ascii")
    port.receive(b"DREAMPAD/1 STAT " + token + b" 10 100 200 300 400\n")
    assert not measurements
    port.receive(b"DREAMPAD/1 PONG " + token + b"\n")
    port.receive(b"DREAMPAD/1 STAT " + b"0" * 32 + b" 10 100 200 300 400\n")
    assert not measurements
    port.receive(b"DREAMPAD/1 STAT " + token + b" 10 100 200 ")
    port.receive(b"300 400\r\n")
    assert measurements[-1] == DeviceMetrics(10, 100, 200, 300, 400)
    port.receive(b"DREAMPAD/1 STAT " + token + b" 11 100 200 300 400\n")
    assert len(measurements) == 1
    probe.close()
    assert measurements[-1] is None
    app.processEvents()


def test_telemetry_rejects_bad_values_and_expires_with_older_firmware(monkeypatch):
    app = QApplication.instance() or QApplication([])
    clock = [10.0]
    monkeypatch.setattr("dreampad.device_probe.time.monotonic", lambda: clock[0])
    port = FakePort()
    probe = DeviceProbe(port=port)
    measurements, errors = [], []
    probe.metrics_changed.connect(measurements.append)
    probe.metrics_error.connect(errors.append)
    probe.open("COM3")
    token = probe.pending.encode("ascii")
    port.receive(b"DREAMPAD/1 PONG " + token + b"\n")
    port.receive(b"DREAMPAD/1 STAT " + token + b" 10 300 200 300 400\n")
    assert errors and not measurements
    probe.poll()
    token = probe.pending.encode("ascii")
    port.receive(b"DREAMPAD/1 PONG " + token + b"\n")
    port.receive(b"DREAMPAD/1 STAT " + token + b" 10 100 200 300 400\n")
    assert measurements[-1] == DeviceMetrics(10, 100, 200, 300, 400)
    clock[0] += 4
    probe.poll()
    assert measurements[-1] is None
    probe.close()
    app.processEvents()


@pytest.mark.parametrize("values", [
    b"1 -1 20 30 40",
    b"1 10 20 30",
    b"1 10 20 30 40 extra",
    b"1 10 20 30 4294967296",
    b"18446744073709551616 10 20 30 40",
])
def test_telemetry_reports_malformed_frames(values):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    errors = []
    probe.metrics_error.connect(errors.append)
    probe.open("COM3")
    token = probe.pending.encode("ascii")
    port.receive(b"DREAMPAD/1 PONG " + token + b"\nDREAMPAD/1 STAT " + token + b" " + values + b"\n")
    assert errors == ["Telemetry: invalid device response"]
    assert probe.metrics is None
    probe.close()
    app.processEvents()


@pytest.mark.parametrize(("temperature", "expected"), [(b"365", 365), (b"-25", -25), (b"-", None)])
def test_firmware_info_is_matched_and_cleared_on_disconnect(temperature, expected):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    received = []
    probe.info_changed.connect(received.append)
    probe.open("COM3")
    token = probe.pending.encode("ascii")
    port.receive(b"DREAMPAD/1 INFO " + token + b" 0.1.0-dev " + temperature + b"\n")
    assert not received
    port.receive(b"DREAMPAD/1 PONG " + token + b"\n")
    port.receive(b"DREAMPAD/1 INFO " + b"0" * 32 + b" 0.1.0-dev 100\n")
    assert not received
    port.receive(b"DREAMPAD/1 INFO " + token + b" 0.1.0-dev " + temperature + b"\n")
    assert received == [DeviceInfo("0.1.0-dev", expected)]
    port.receive(b"DREAMPAD/1 INFO " + token + b" 0.1.0-dev 100\n")
    assert len(received) == 1
    probe.close()
    assert received[-1] is None
    app.processEvents()


@pytest.mark.parametrize("values", [
    b"0.1.0 -101", b"0.1.0 801", b"0.1.0 +10", b"0.1.0 12.3",
    b"0.1.0 10 extra", b"a" * 32 + b" 10", b"invalid/version 10",
])
def test_firmware_info_reports_invalid_values(values):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    errors = []
    probe.info_error.connect(errors.append)
    probe.open("COM3")
    token = probe.pending.encode("ascii")
    port.receive(b"DREAMPAD/1 PONG " + token + b"\nDREAMPAD/1 INFO " + token + b" " + values + b"\n")
    assert errors == ["Device info: invalid response"]
    assert probe.info is None
    probe.close()
    app.processEvents()


def test_firmware_info_expires_if_no_fresh_data(monkeypatch):
    app = QApplication.instance() or QApplication([])
    clock = [10.0]
    monkeypatch.setattr("dreampad.device_probe.time.monotonic", lambda: clock[0])
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.open("COM3")
    token = probe.pending.encode("ascii")
    port.receive(b"DREAMPAD/1 PONG " + token + b"\nDREAMPAD/1 INFO " + token + b" 0.1.0-dev 365\n")
    assert probe.info == DeviceInfo("0.1.0-dev", 365)
    clock[0] += 3
    probe.poll()
    assert probe.info is None
    probe.close()
    app.processEvents()


def test_profile_page_frames_encode_only_labels_positions_and_colors():
    slots = [None] * PAGE_SIZE
    slots[17] = "fit"
    page = Page("Widok CAD", tuple(slots))
    frames = encode_page_frames("a" * 32, "b" * 32, 1, 3, page, (
        Button("fit", "Dopasuj", color="#ABC123", icon="local.png", shortcut="Ctrl+F"),
    ))
    assert frames == [
        b"DREAMPAD/1 PAGE_BEGIN " + b"a" * 32 + b" " + b"b" * 32 + b" 1 3 5769646f6b20434144 G\n",
        b"DREAMPAD/1 TILE " + b"a" * 32 + b" " + b"b" * 32 + b" 17 ABC123 446f706173756a\n",
        b"DREAMPAD/1 PAGE_COMMIT " + b"a" * 32 + b" " + b"b" * 32 + b"\n",
    ]
    assert max(map(len, frames)) <= 256
    assert all(b"Ctrl+F" not in frame and b"local.png" not in frame for frame in frames)


def test_clock_requires_capability_and_encodes_widget_tile():
    page = Page("Home", ("clock",) + (None,) * (PAGE_SIZE - 1))
    button = Button("clock", "Clock", action_type="clock")
    with pytest.raises(ValueError, match="clock widget"):
        encode_page_frames("a" * 32, "b" * 32, 0, 1, page, (button,))
    frames = encode_page_frames("a" * 32, "b" * 32, 0, 1, page, (button,), clock_supported=True)
    assert frames[1] == b"DREAMPAD/1 TILE " + b"a" * 32 + b" " + b"b" * 32 + b" 0 0078D4 C\n"


def test_clock_sync_uses_current_nonce_and_is_not_sent_without_capability(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr("dreampad.device_probe.time.strftime", lambda _format: "12:34:56")
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1\n".encode())
    assert not any(b" TIME " in frame for frame in port.writes)
    probe.poll()
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 clock-v1\n".encode())
    assert port.writes[-1] == f"DREAMPAD/1 TIME {nonce} 12:34:56\n".encode()
    probe.poll()
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 clock-v1\n".encode())
    assert sum(frame == f"DREAMPAD/1 TIME {nonce} 12:34:56\n".encode() for frame in port.writes) == 1
    probe.close()
    app.processEvents()


def test_device_theme_follows_host_and_resynchronizes_after_heartbeat():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.set_theme("light")
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 theme-v1\n".encode())
    assert port.writes[-1] == f"DREAMPAD/1 THEME {nonce} light\n".encode()
    probe.set_theme("dark")
    assert port.writes[-1] == f"DREAMPAD/1 THEME {nonce} dark\n".encode()
    probe.poll()
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 theme-v1\n".encode())
    assert sum(frame == f"DREAMPAD/1 THEME {nonce} dark\n".encode() for frame in port.writes) == 1
    probe.close()
    app.processEvents()


def test_icon_frames_preserve_transparency_and_multiple_icons(tmp_path):
    app = QApplication.instance() or QApplication([])
    image = QImage(98, 80, QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    image.setPixelColor(20, 20, QColor("red"))
    image.setPixelColor(40, 40, QColor(0, 0, 255, 128))
    assert image.save(str(tmp_path / "icon.png"), "PNG")
    buttons = (Button("one", "", color="#00FF00", icon="icon.png"),
               Button("two", "", color="#000000", icon="icon.png"),
               Button("text", "Fit", icon="missing.png"))
    page = Page("CAD", ("one", "two", "text") + (None,) * (PAGE_SIZE - 3))
    frames = encode_page_frames("a" * 32, "b" * 32, 0, 1, page, buttons, icon_base=tmp_path)
    assert max(map(len, frames)) <= 256
    for slot in (0, 1):
        tile = next(frame.split() for frame in frames if frame.startswith(b"DREAMPAD/1 TILE ")
                    and int(frame.split()[4]) == slot)
        parts = [frame.split() for frame in frames if frame.startswith(b"DREAMPAD/1 ICON_DATA ")
                 and int(frame.split()[4]) == slot]
        assert [int(part[5]) for part in parts] == list(range(0, 98 * 80 * 2, 64))
        pixels = b"".join(bytes.fromhex(part[6].decode()) for part in parts)
        assert len(pixels) == 98 * 80 * 2
        assert int(tile[6][1:], 16) == zlib.crc32(pixels)
        rendered = QImage(pixels, 98, 80, 196, QImage.Format.Format_RGB16)
        background = rendered.pixelColor(0, 0)
        assert background.green() == (255 if slot == 0 else 0)
        assert rendered.pixelColor(20, 20).red() > 245
        mixed = rendered.pixelColor(40, 40)
        assert 115 <= mixed.blue() <= 140
        assert (115 <= mixed.green() <= 140) if slot == 0 else (mixed.green() == 0)
    assert any(frame.endswith(b" 2 0078D4 466974\n") for frame in frames)
    app.processEvents()


def test_icon_frames_report_missing_png(tmp_path):
    page = Page("CAD", ("icon",) + (None,) * (PAGE_SIZE - 1))
    with pytest.raises(ValueError, match="Icon for position 1"):
        encode_page_frames("a" * 32, "b" * 32, 0, 1, page,
                           (Button("icon", "", icon="missing.png"),), icon_base=tmp_path)


@pytest.mark.parametrize("background", ["#0b112b", "#f2f5ff"])
def test_icon_frames_blend_with_requested_screen_background(tmp_path, background):
    image = QImage(20, 20, QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    image.setPixelColor(10, 10, QColor("red"))
    assert image.save(str(tmp_path / "icon.png"))
    button = Button("icon", "", color="#00FF00", icon="icon.png")
    page = Page("Page", ("icon",) + (None,) * (PAGE_SIZE - 1))
    frames = encode_page_frames("a" * 32, "b" * 32, 0, 1, page, (button,), icon_base=tmp_path,
                                icon_background=background)
    tile = next(frame.split() for frame in frames if frame.startswith(b"DREAMPAD/1 TILE "))
    assert tile[5].decode() == background[1:].upper()
    pixels = b"".join(bytes.fromhex(frame.split()[6].decode()) for frame in frames
                      if frame.startswith(b"DREAMPAD/1 ICON_DATA "))
    rendered = QImage(pixels, 98, 80, 196, QImage.Format.Format_RGB16)
    expected = QColor(background)
    actual = rendered.pixelColor(0, 0)
    assert all(abs(a - b) <= 8 for a, b in zip(actual.getRgb()[:3], expected.getRgb()[:3]))


@pytest.mark.parametrize("deferred", [False, True])
def test_send_page_uses_theme_background_only_for_capable_firmware(tmp_path, deferred):
    app = QApplication.instance() or QApplication([])
    image = QImage(20, 20, QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    assert image.save(str(tmp_path / "icon.png"))
    button = Button("icon", "", color="#00FF00", icon="icon.png")
    page = Page("Page", ("icon",) + (None,) * (PAGE_SIZE - 1))
    digests = []
    for theme, capable, expected in (("dark", True, b"0B112B"),
                                      ("light", True, b"F2F5FF"),
                                      ("dark", False, b"00FF00")):
        port = FakePort()
        port.opened = True
        probe = DeviceProbe(port=port)
        probe.connected = True
        probe.session_nonce = "a" * 32
        probe.icon_base = tmp_path
        probe.device_theme = theme
        capabilities = {"page-v1", "grid-20-v1", "page-flow-v1", "icon-raw-v1", "icon-fit-v1",
                        "icon-bulk-v1", "icon-cache-v1"}
        if capable:
            capabilities.add("icon-background-v1")
        probe.capabilities = frozenset(capabilities)
        if deferred:
            probe.pending = "a" * 32
        probe.send_page(page, 0, 1, (button,))
        if deferred:
            assert probe.deferred_page is not None
            probe.start_deferred_page()
        frames = list(probe.pending_frames)
        tile = next(frame.split() for frame in frames if frame.startswith(b"DREAMPAD/1 TILE "))
        reference = next(frame.split() for frame in frames if frame.startswith(b"DREAMPAD/1 ICON_REF "))
        assert tile[5] == expected
        digests.append((tile[6], reference[5]))
        probe.close()
    assert len({crc for crc, _ in digests}) == 3
    assert len({digest for _, digest in digests}) == 3
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_theme_change_resends_displayed_icon_page_after_transfer(tmp_path, monkeypatch):
    from dreampad.app import MainWindow, display_page_key

    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.list.setCurrentRow(1)
    assert window.update_buttons((Button("icon", "", icon="icon.png"),))
    profile = window.profiles[1]
    window._displayed_page = ("a" * 32, display_page_key(profile, 0), len(profile.pages))
    probe = window.device_probe
    probe.connected = True
    probe.capabilities = frozenset({"icon-background-v1"})
    probe.pending_transfer = ("b" * 32, 0)
    probe.device_theme = "dark"
    monkeypatch.setattr(probe, "set_theme", lambda theme: setattr(probe, "device_theme", theme))
    sent = []
    monkeypatch.setattr(window, "send_profile_page", lambda target, index: sent.append((target.id, index)))
    window.theme = "light"
    window.apply_theme()
    assert not sent and window._icon_theme_refresh_pending
    probe.pending_transfer = None
    window.refresh_icon_theme()
    assert sent == [(profile.id, 0)] and not window._icon_theme_refresh_pending
    window.close()
    app.processEvents()


def test_icons_require_matching_firmware_capability(tmp_path):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    errors = []
    probe.page_send_error.connect(errors.append)
    probe.icon_base = tmp_path
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} "
                 "page-v1 grid-20-v1 page-flow-v1 icon-raw-v1\n".encode())
    probe.send_page(Page("CAD", ("icon",) + (None,) * (PAGE_SIZE - 1)), 0, 1,
                    (Button("icon", "", icon="icon.png"),))
    assert errors and "update the firmware" in errors[-1]
    assert not any(frame.startswith(b"DREAMPAD/1 PAGE_BEGIN") for frame in port.writes)
    probe.close()
    app.processEvents()


@pytest.mark.parametrize(
    ("home", "source", "expected"),
    [(False, (200, 100), (98, 49)), (True, (200, 100), (148, 74)),
     (False, (100, 200), (40, 80)), (True, (100, 200), (37, 74))],
)
def test_icons_fill_available_area_without_distortion(tmp_path, home, source, expected):
    image = QImage(*source, QImage.Format.Format_RGB32)
    image.fill(QColor("red"))
    assert image.save(str(tmp_path / "icon.png"), "PNG")
    page = Page("Page", ("icon",) + (None,) * (PAGE_SIZE - 1))
    frames = encode_page_frames("a" * 32, "b" * 32, 0, 1, page,
                                (Button("icon", "", color="#000000", icon="icon.png"),),
                                icon_base=tmp_path, home=home)
    pixels = b"".join(bytes.fromhex(frame.split()[6].decode()) for frame in frames
                      if frame.startswith(b"DREAMPAD/1 ICON_DATA "))
    width, height = (204, 74) if home else (98, 80)
    rendered = QImage(pixels, width, height, width * 2, QImage.Format.Format_RGB16)
    coordinates = [(x, y) for y in range(height) for x in range(width)
                   if rendered.pixelColor(x, y).red() > 200]
    assert max(x for x, _ in coordinates) - min(x for x, _ in coordinates) + 1 == expected[0]
    assert max(y for _, y in coordinates) - min(y for _, y in coordinates) + 1 == expected[1]


def test_full_page_of_icons_fits_protocol_limits(tmp_path):
    image = QImage(72, 72, QImage.Format.Format_ARGB32)
    image.fill(QColor("blue"))
    assert image.save(str(tmp_path / "icon.png"), "PNG")
    buttons = tuple(Button(str(i), "", icon="icon.png") for i in range(PAGE_SIZE))
    page = Page("CAD", tuple(button.id for button in buttons))
    frames = encode_page_frames("a" * 32, "b" * 32, 0, 1, page, buttons, icon_base=tmp_path)
    assert len(frames) == 2 + PAGE_SIZE * (1 + 98 * 80 * 2 // 64)
    assert max(map(len, frames)) <= 256
    assert frames[-2].split()[4:6] == [str(PAGE_SIZE - 1).encode(), b"15616"]


def test_builtin_folder_icon_fills_device_tile(tmp_path):
    from dreampad.preview import FOLDER_ICON

    button = Button("folder", "", icon=FOLDER_ICON, color="#30345D",
                    action_type="folder", folder_path=str(tmp_path))
    page = Page("Page", ("folder",) + (None,) * (PAGE_SIZE - 1))
    frames = encode_page_frames("a" * 32, "b" * 32, 0, 1, page, (button,), icon_base=tmp_path)
    pixels = bytes.fromhex(b"".join(frame.split()[-1] for frame in frames
                                    if frame.startswith(b"DREAMPAD/1 ICON_DATA ")).decode("ascii"))
    assert len(pixels) == 98 * 80 * 2
    image = QImage(pixels, 98, 80, QImage.Format.Format_RGB16)
    background = image.pixel(0, 0)
    changed = [(x, y) for y in range(80) for x in range(98) if image.pixel(x, y) != background]
    assert len(changed) > 98 * 80 * 0.4
    assert max(x for x, _ in changed) - min(x for x, _ in changed) >= 85


@pytest.mark.parametrize("home", [False, True])
def test_folder_names_are_rendered_into_distinct_cached_device_icons(tmp_path, home):
    from dreampad.preview import FOLDER_ICON

    app = QApplication.instance() or QApplication([])
    buttons = tuple(Button(str(i), name, icon=FOLDER_ICON, color="#30345D",
                           action_type="folder", folder_path=str(tmp_path))
                    for i, name in enumerate(("Dokumenty", "Pobrane", "")))
    page = Page("Page", ("0", "1", "2") + (None,) * (PAGE_SIZE - 3))
    frames = encode_page_frames("a" * 32, "b" * 32, 0, 1, page, buttons, icon_base=tmp_path,
                                fast_icons=True, cache_icons=True, home=home)
    tiles = [frame.split() for frame in frames if frame.startswith(b"DREAMPAD/1 TILE ")]
    assert len(tiles) == 3 and all(tile[6].startswith(b"I") for tile in tiles)
    assert len({tile[6] for tile in tiles}) == 3
    app.processEvents()


def test_bulk_icon_frames_are_bounded_and_preserve_pixels_and_digest(tmp_path):
    image = QImage(72, 72, QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    assert image.save(str(tmp_path / "icon.png"), "PNG")
    buttons = tuple(Button(str(i), "", color=f"#{i * 8:02x}00ff", icon="icon.png") for i in range(PAGE_SIZE))
    page = Page("CAD", tuple(button.id for button in buttons))
    old = encode_page_frames("a" * 32, "b" * 32, 0, 1, page, buttons, icon_base=tmp_path)
    frames = encode_page_frames("a" * 32, "b" * 32, 0, 1, page, buttons,
                                icon_base=tmp_path, fast_icons=True, cache_icons=True)
    assert len(frames) == 2 + PAGE_SIZE * (1 + 1 + 16)
    assert len(frames) < len(old) / 10
    assert sum(map(len, frames)) < sum(map(len, old)) / 2
    digests = set()
    for slot in range(PAGE_SIZE):
        tile = next(frame.split() for frame in frames if frame.startswith(b"DREAMPAD/1 TILE ")
                    and int(frame.split()[4]) == slot)
        reference = next(frame.split() for frame in frames if frame.startswith(b"DREAMPAD/1 ICON_REF ")
                         and int(frame.split()[4]) == slot)
        chunks = [frame.split(b"\n", 1) for frame in frames if frame.startswith(b"DREAMPAD/1 ICON_BLOB ")
                  and int(frame.split(b"\n", 1)[0].split()[4]) == slot]
        assert [int(header.split()[5]) for header, _ in chunks] == list(range(0, 98 * 80 * 2, 1024))
        assert all(int(header.split()[6]) == len(data) <= 1024 for header, data in chunks)
        pixels = b"".join(data for _, data in chunks)
        assert len(pixels) == 98 * 80 * 2 and zlib.crc32(pixels) == int(tile[6][1:], 16)
        assert hashlib.sha256(pixels).hexdigest().encode() == reference[5]
        digests.add(reference[5])
    assert len(digests) == PAGE_SIZE


def test_bulk_transfer_does_not_require_cache_capability(tmp_path):
    app = QApplication.instance() or QApplication([])
    image = QImage(72, 72, QImage.Format.Format_ARGB32)
    image.fill(QColor("blue"))
    assert image.save(str(tmp_path / "icon.png"), "PNG")
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.icon_base = tmp_path
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} "
                 "page-v1 grid-20-v1 page-flow-v1 icon-raw-v1 icon-fit-v1 icon-bulk-v1\n".encode())
    probe.send_page(Page("CAD", ("icon",) + (None,) * (PAGE_SIZE - 1)), 0, 1,
                    (Button("icon", "", icon="icon.png"),))
    transfer_id = probe.pending_transfer[0]
    while probe.expected_frame_ack is not None:
        port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} {probe.expected_frame_ack}\n".encode())
    assert sum(frame.startswith(b"DREAMPAD/1 ICON_BLOB ") for frame in port.writes) == 16
    assert not any(frame.startswith(b"DREAMPAD/1 ICON_REF ") for frame in port.writes)
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer_id} 0\n".encode())
    assert probe.pending_transfer is None
    probe.close()
    app.processEvents()


def test_icon_cache_hit_miss_reconnect_and_checked_acknowledgements(tmp_path):
    app = QApplication.instance() or QApplication([])
    image = QImage(72, 72, QImage.Format.Format_ARGB32)
    image.fill(QColor("red"))
    assert image.save(str(tmp_path / "icon.png"), "PNG")
    buttons = tuple(Button(str(i), "", icon="icon.png") for i in range(PAGE_SIZE))
    page = Page("CAD", tuple(button.id for button in buttons))
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.icon_base = tmp_path
    errors = []
    probe.page_send_error.connect(errors.append)
    cache = set()

    def connect():
        probe.open("COM3")
        nonce = probe.pending
        port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} "
                     "page-v1 grid-20-v1 page-flow-v1 icon-raw-v1 icon-fit-v1 icon-bulk-v1 icon-cache-v1\n".encode())
        return nonce

    def transfer(nonce):
        start = len(port.writes)
        probe.send_page(page, 0, 1, buttons)
        transfer_id = probe.pending_transfer[0]
        while probe.expected_frame_ack is not None:
            sequence = probe.expected_frame_ack
            frame = port.writes[-1]
            suffix = ""
            if frame.startswith(b"DREAMPAD/1 ICON_REF "):
                digest = frame.split()[5]
                suffix = " HIT" if digest in cache else " MISS"
                cache.add(digest)
                count = len(port.writes)
                port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} {sequence} BAD\n".encode())
                port.receive(f"DREAMPAD/1 PAGE_NEXT {'0' * 32} {transfer_id} {sequence}{suffix}\n".encode())
                assert len(port.writes) == count
            port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} {sequence}{suffix}\n".encode())
        assert port.writes[-1].startswith(b"DREAMPAD/1 PAGE_COMMIT ")
        port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer_id} 0\n".encode())
        assert probe.pending_transfer is None
        return port.writes[start:]

    nonce = connect()
    first = transfer(nonce)
    assert sum(frame.startswith(b"DREAMPAD/1 ICON_BLOB ") for frame in first) == 16
    second = transfer(nonce)
    assert not any(frame.startswith(b"DREAMPAD/1 ICON_BLOB ") for frame in second)
    probe.close()
    cache.clear()
    nonce = connect()
    after_restart = transfer(nonce)
    assert sum(frame.startswith(b"DREAMPAD/1 ICON_BLOB ") for frame in after_restart) == 16
    assert not errors
    probe.close()
    app.processEvents()


@pytest.mark.parametrize("cache_result", ["HIT", "MISS"])
@pytest.mark.parametrize("deferred", [False, True])
def test_compact_icon_reference_respects_flow_control(tmp_path, cache_result, deferred):
    app = QApplication.instance() or QApplication([])
    image = QImage(72, 72, QImage.Format.Format_ARGB32)
    image.fill(QColor("red"))
    assert image.save(str(tmp_path / "icon.png"), "PNG")
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.icon_base = tmp_path
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} "
                 "page-v1 grid-20-v1 page-flow-v1 icon-raw-v1 icon-fit-v1 icon-bulk-v1 icon-cache-v2\n".encode())
    if deferred:
        probe.pending = "a" * 32
    probe.send_page(Page("CAD", ("icon",) + (None,) * (PAGE_SIZE - 1)), 0, 1,
                    (Button("icon", "", icon="icon.png"),))
    if deferred:
        probe.start_deferred_page()
    transfer_id = probe.pending_transfer[0]
    port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} 0\n".encode())
    compact = port.writes[-1]
    assert compact.startswith(b"DREAMPAD/1 ICON_TILE ") and len(compact) <= 253
    pixels = b"".join(frame.split(b"\n", 1)[1] for frame in probe.pending_frames
                      if frame.startswith(b"DREAMPAD/1 ICON_BLOB "))
    fields = compact.split()
    assert int(fields[6], 16) == zlib.crc32(pixels)
    assert fields[7] == hashlib.sha256(pixels).hexdigest().encode()
    assert probe.expected_frame_ack == 1
    count = len(port.writes)
    port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} 2 {cache_result}\n".encode())
    port.receive(f"DREAMPAD/1 PAGE_NEXT {'0' * 32} {transfer_id} 1 {cache_result}\n".encode())
    port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} 1 BAD\n".encode())
    assert len(port.writes) == count
    port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} 1 {cache_result}\n".encode())
    while probe.expected_frame_ack is not None:
        assert cache_result == "MISS"
        assert port.writes[-1].startswith(b"DREAMPAD/1 ICON_BLOB ")
        port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} {probe.expected_frame_ack}\n".encode())
    assert port.writes[-1].startswith(b"DREAMPAD/1 PAGE_COMMIT ")
    assert sum(frame.startswith(b"DREAMPAD/1 ICON_BLOB ") for frame in port.writes) == (
        16 if cache_result == "MISS" else 0
    )
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer_id} 0\n".encode())
    assert probe.pending_transfer is None
    probe.close()
    app.processEvents()


@pytest.mark.parametrize(("capabilities", "expected_frames"), [
    ("icon-cache-v1", 2 + PAGE_SIZE * 2),
    ("icon-cache-v1 icon-cache-v2", 2 + PAGE_SIZE),
])
def test_usb_cached_page_frame_count(tmp_path, capabilities, expected_frames):
    app = QApplication.instance() or QApplication([])
    image = QImage(72, 72, QImage.Format.Format_ARGB32)
    image.fill(QColor("red"))
    assert image.save(str(tmp_path / "icon.png"), "PNG")
    buttons = tuple(Button(str(i), "", icon="icon.png") for i in range(PAGE_SIZE))
    page = Page("CAD", tuple(button.id for button in buttons))
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.icon_base = tmp_path
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} "
                 f"page-v1 grid-20-v1 page-flow-v1 icon-raw-v1 icon-fit-v1 icon-bulk-v1 {capabilities}\n".encode())
    start = len(port.writes)
    probe.send_page(page, 0, 1, buttons)
    transfer_id = probe.pending_transfer[0]
    while probe.expected_frame_ack is not None:
        suffix = " HIT" if probe.expected_icon_reference else ""
        port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} {probe.expected_frame_ack}{suffix}\n".encode())
    frames = port.writes[start:]
    assert len(frames) == expected_frames
    assert frames[-1].startswith(b"DREAMPAD/1 PAGE_COMMIT ")
    assert not any(frame.startswith(b"DREAMPAD/1 ICON_BLOB ") for frame in frames)
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer_id} 0\n".encode())
    probe.close()
    app.processEvents()


@pytest.mark.parametrize("interruption", ["timeout", "error", "disconnect"])
def test_compact_reference_stops_on_interruption(tmp_path, monkeypatch, interruption):
    app = QApplication.instance() or QApplication([])
    image = QImage(72, 72, QImage.Format.Format_ARGB32)
    image.fill(QColor("red"))
    assert image.save(str(tmp_path / "icon.png"), "PNG")
    clock = [10.0]
    monkeypatch.setattr("dreampad.device_probe.time.monotonic", lambda: clock[0])
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.icon_base = tmp_path
    errors = []
    probe.page_send_error.connect(errors.append)
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} "
                 "page-v1 grid-20-v1 page-flow-v1 icon-raw-v1 icon-fit-v1 icon-bulk-v1 icon-cache-v2\n".encode())
    probe.send_page(Page("CAD", ("icon",) + (None,) * (PAGE_SIZE - 1)), 0, 1,
                    (Button("icon", "", icon="icon.png"),))
    transfer_id = probe.pending_transfer[0]
    port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} 0\n".encode())
    assert port.writes[-1].startswith(b"DREAMPAD/1 ICON_TILE ")
    if interruption == "timeout":
        clock[0] += 11
        probe.poll()
    elif interruption == "error":
        port.receive(f"DREAMPAD/1 PAGE_ERROR {nonce} {transfer_id} invalid-page\n".encode())
    else:
        probe.close()
    assert errors and probe.pending_transfer is None and not probe.pending_frames
    count = len(port.writes)
    port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} 1 HIT\n".encode())
    assert len(port.writes) == count
    probe.close()
    app.processEvents()


def test_legacy_cache_capability_keeps_existing_frames(tmp_path):
    app = QApplication.instance() or QApplication([])
    image = QImage(72, 72, QImage.Format.Format_ARGB32)
    image.fill(QColor("red"))
    assert image.save(str(tmp_path / "icon.png"), "PNG")
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.icon_base = tmp_path
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} "
                 "page-v1 grid-20-v1 page-flow-v1 icon-raw-v1 icon-fit-v1 icon-bulk-v1 icon-cache-v1\n".encode())
    probe.send_page(Page("CAD", ("icon",) + (None,) * (PAGE_SIZE - 1)), 0, 1,
                    (Button("icon", "", icon="icon.png"),))
    transfer_id = probe.pending_transfer[0]
    port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} 0\n".encode())
    assert port.writes[-1].startswith(b"DREAMPAD/1 TILE ")
    port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} 1\n".encode())
    assert port.writes[-1].startswith(b"DREAMPAD/1 ICON_REF ")
    probe.close()
    app.processEvents()


@pytest.mark.parametrize(("code", "message"), [
    ("icon-checksum", "device rejected the icon checksum"),
    ("invalid-page", "device rejected incomplete or invalid page data"),
    ("superseded", "superseded by local navigation"),
    ("local-pending", "waiting for local navigation synchronization"),
])
def test_device_page_error_stops_transfer(tmp_path, code, message):
    app = QApplication.instance() or QApplication([])
    image = QImage(72, 72, QImage.Format.Format_ARGB32)
    image.fill(QColor("red"))
    assert image.save(str(tmp_path / "icon.png"), "PNG")
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.icon_base = tmp_path
    errors = []
    probe.page_send_error.connect(errors.append)
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} "
                 "page-v1 grid-20-v1 page-flow-v1 icon-raw-v1 icon-fit-v1 icon-bulk-v1 icon-cache-v1\n".encode())
    probe.send_page(Page("CAD", ("icon",) + (None,) * (PAGE_SIZE - 1)), 0, 1,
                    (Button("icon", "", icon="icon.png"),))
    transfer_id = probe.pending_transfer[0]
    port.receive(f"DREAMPAD/1 PAGE_ERROR {nonce} {transfer_id} {code}\n".encode())
    assert errors == [f"Page transfer failed: {message}."]
    assert probe.pending_transfer is None and not probe.pending_frames
    probe.close()
    app.processEvents()


def test_icon_transfer_requires_capability_and_survives_long_flow_control(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    image = QImage(72, 72, QImage.Format.Format_ARGB32)
    image.fill(QColor("red"))
    assert image.save(str(tmp_path / "icon.png"), "PNG")
    clock = [10.0]
    monkeypatch.setattr("dreampad.device_probe.time.monotonic", lambda: clock[0])
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.icon_base = tmp_path
    errors = []
    probe.page_send_error.connect(errors.append)
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 page-flow-v1\n".encode())
    page = Page("CAD", ("icon",) + (None,) * (PAGE_SIZE - 1))
    button = Button("icon", "", icon="icon.png")
    probe.send_page(page, 0, 1, (button,))
    assert "does not support device icons" in errors[-1]
    assert probe.pending_transfer is None
    probe.capabilities = frozenset({"page-v1", "grid-20-v1", "page-flow-v1", "icon-raw-v1", "icon-fit-v1"})
    probe.send_page(page, 0, 1, (button,))
    transfer_id = probe.pending_transfer[0]
    sequences = []
    while probe.expected_frame_ack is not None:
        sequence = probe.expected_frame_ack
        sequences.append(sequence)
        clock[0] += 0.1
        probe.poll()
        port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} {sequence}\n".encode())
    assert max(sequences) > 99
    assert clock[0] > 20
    assert port.writes[-1].startswith(b"DREAMPAD/1 PAGE_COMMIT ")
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer_id} 0\n".encode())
    assert probe.pending_transfer is None and len(errors) == 1
    probe.close()
    app.processEvents()


@pytest.mark.parametrize(("title", "button_name"), [
    ("x" * 65, "Fit"), ("Page\n1", "Fit"), ("Page", "x" * 65), ("Page", "bad\x00name"),
])
def test_profile_page_frames_reject_unsafe_or_oversized_text(title, button_name):
    slots = ["fit"] + [None] * (PAGE_SIZE - 1)
    with pytest.raises(ValueError):
        encode_page_frames("a" * 32, "b" * 32, 0, 1, Page(title, tuple(slots)), (
            Button("fit", button_name),
        ))


def test_profile_page_frames_reject_invalid_reference_token_and_color():
    with pytest.raises(ValueError, match="token"):
        encode_page_frames("bad", "b" * 32, 0, 1, Page("Page", (None,) * PAGE_SIZE), ())
    slots = ["missing"] + [None] * (PAGE_SIZE - 1)
    with pytest.raises(ValueError, match="missing button"):
        encode_page_frames("a" * 32, "b" * 32, 0, 1, Page("Page", tuple(slots)), ())
    slots[0] = "fit"
    with pytest.raises(ValueError, match="color"):
        encode_page_frames("a" * 32, "b" * 32, 0, 1, Page("Page", tuple(slots)), (
            Button("fit", "Fit", color="red"),
        ))


def test_page_send_requires_capability_and_waits_for_matching_ack():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    statuses, errors = [], []
    probe.page_sent.connect(statuses.append)
    probe.page_send_error.connect(errors.append)
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\n".encode())
    slots = ("fit",) + (None,) * (PAGE_SIZE - 1)
    page = Page("CAD", slots)
    button = Button("fit", "Fit")
    probe.send_page(page, 0, 1, (button,))
    assert "does not support" in errors[-1]
    port.receive(f"DREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1\n".encode())
    probe.send_page(page, 0, 1, (button,))
    transfer_id = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {'0' * 32} 0\n".encode())
    assert not statuses
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer_id} 0\n".encode())
    assert statuses == ["Page 1 sent to display."]
    assert probe.pending_transfer is None
    probe.close()
    app.processEvents()


def test_flow_control_waits_for_each_matching_frame_acknowledgement():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 page-flow-v1\n".encode())
    page = Page("CAD", ("fit",) + (None,) * (PAGE_SIZE - 1))
    probe.send_page(page, 0, 1, (Button("fit", "Fit"),))
    transfer_id = probe.pending_transfer[0]
    assert port.writes[-1].startswith(b"DREAMPAD/1 PAGE_BEGIN ")
    sent_count = len(port.writes)
    probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} 1\n".encode())
    port.receive(f"DREAMPAD/1 PAGE_NEXT {'0' * 32} {transfer_id} 0\n".encode())
    assert len(port.writes) == sent_count
    port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} 0\n".encode())
    assert port.writes[-1].startswith(b"DREAMPAD/1 TILE ")
    sent_count = len(port.writes)
    port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} 0\n".encode())
    assert len(port.writes) == sent_count
    port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} 1\n".encode())
    assert port.writes[-1].startswith(b"DREAMPAD/1 PAGE_COMMIT ")
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer_id} 0\n".encode())
    assert probe.pending_transfer is None
    probe.close()
    app.processEvents()


def test_long_transfer_refreshes_heartbeat_before_next_transfer(monkeypatch):
    app = QApplication.instance() or QApplication([])
    clock = [10.0]
    monkeypatch.setattr("dreampad.device_probe.time.monotonic", lambda: clock[0])
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 page-flow-v1\n".encode())
    page = Page("CAD", (None,) * PAGE_SIZE)
    probe.send_page(page, 0, 1, ())
    transfer_id = probe.pending_transfer[0]
    port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} 0\n".encode())
    clock[0] += 4
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer_id} 0\n".encode())
    assert probe.pending is not None
    assert "page-v1" in probe.capabilities
    writes = len(port.writes)
    probe.send_page(page, 0, 1, ())
    assert len(port.writes) == writes
    new_nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {new_nonce}\nDREAMPAD/1 CAPS {new_nonce} page-v1 grid-20-v1 page-flow-v1\n".encode())
    assert port.writes[-1].startswith(f"DREAMPAD/1 PAGE_BEGIN {new_nonce} ".encode())
    probe.close()
    app.processEvents()


def test_missing_flow_control_acknowledgement_times_out(monkeypatch):
    app = QApplication.instance() or QApplication([])
    clock = [10.0]
    monkeypatch.setattr("dreampad.device_probe.time.monotonic", lambda: clock[0])
    port = FakePort()
    probe = DeviceProbe(port=port)
    errors = []
    probe.page_send_error.connect(errors.append)
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 page-flow-v1\n".encode())
    probe.send_page(Page("CAD", (None,) * PAGE_SIZE), 0, 1, ())
    clock[0] += 10
    probe.poll()
    assert errors == ["Page transfer timed out; device did not acknowledge it."]
    assert probe.pending_transfer is None and probe.expected_frame_ack is None
    probe.close()
    app.processEvents()


def test_heartbeat_waits_until_page_transfer_is_acknowledged():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1\n".encode())
    probe.send_page(Page("CAD", (None,) * PAGE_SIZE), 0, 1, ())
    transfer_id = probe.pending_transfer[0]
    writes_before_poll = len(port.writes)
    probe.poll()
    assert len(port.writes) == writes_before_poll
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer_id} 0\n".encode())
    probe.poll()
    assert port.writes[-1].startswith(b"DREAMPAD/1 PING ")
    probe.close()
    app.processEvents()


def test_page_transfer_waits_for_pending_heartbeat_and_uses_its_nonce():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1\n".encode())
    probe.poll()
    new_nonce = probe.pending
    writes_before_send = len(port.writes)
    probe.send_page(Page("CAD", (None,) * PAGE_SIZE), 0, 1, ())
    transfer_id = probe.pending_transfer[0]
    assert len(port.writes) == writes_before_send
    port.receive(f"DREAMPAD/1 PONG {new_nonce}\nDREAMPAD/1 CAPS {new_nonce} page-v1 grid-20-v1\n".encode())
    assert port.writes[-1].startswith(f"DREAMPAD/1 PAGE_BEGIN {new_nonce} {transfer_id}".encode())
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {new_nonce} {transfer_id} 0\n".encode())
    assert probe.pending_transfer is None
    probe.close()
    app.processEvents()


def test_deferred_transfer_renegotiates_capabilities_before_sending(tmp_path):
    app = QApplication.instance() or QApplication([])
    image = QImage(72, 72, QImage.Format.Format_ARGB32)
    image.fill(QColor("red"))
    assert image.save(str(tmp_path / "icon.png"), "PNG")
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.icon_base = tmp_path
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} "
                 "page-v1 grid-20-v1 page-flow-v1 icon-raw-v1 icon-fit-v1 icon-bulk-v1 icon-cache-v1\n".encode())
    probe.poll()
    nonce = probe.pending
    probe.send_page(Page("CAD", ("icon",) + (None,) * (PAGE_SIZE - 1)), 0, 1,
                    (Button("icon", "", icon="icon.png"),))
    count = len(port.writes)
    port.receive(f"DREAMPAD/1 PONG {nonce}\n".encode())
    assert len(port.writes) == count
    port.receive(f"DREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 page-flow-v1 icon-raw-v1 icon-fit-v1\n".encode())
    transfer_id = probe.pending_transfer[0]
    while probe.expected_frame_ack is not None:
        port.receive(f"DREAMPAD/1 PAGE_NEXT {nonce} {transfer_id} {probe.expected_frame_ack}\n".encode())
    assert any(frame.startswith(b"DREAMPAD/1 ICON_DATA ") for frame in port.writes)
    assert not any(frame.startswith((b"DREAMPAD/1 ICON_REF ", b"DREAMPAD/1 ICON_BLOB ")) for frame in port.writes)
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer_id} 0\n".encode())
    assert probe.pending_transfer is None
    probe.close()
    app.processEvents()


def test_deferred_page_is_cancelled_if_heartbeat_times_out(monkeypatch):
    app = QApplication.instance() or QApplication([])
    clock = [10.0]
    monkeypatch.setattr("dreampad.device_probe.time.monotonic", lambda: clock[0])
    port = FakePort()
    probe = DeviceProbe(port=port)
    errors = []
    probe.page_send_error.connect(errors.append)
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1\n".encode())
    probe.poll()
    probe.send_page(Page("CAD", (None,) * PAGE_SIZE), 0, 1, ())
    clock[0] += 3
    probe.poll()
    assert not port.isOpen()
    assert probe.pending_transfer is None and probe.deferred_page is None
    assert errors == ["USB connection closed before the page transfer was acknowledged."]
    assert not any(b"PAGE_BEGIN" in frame for frame in port.writes)
    app.processEvents()


def test_page_request_requires_current_session_and_navigation_capability():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    requests = []
    probe.page_requested.connect(lambda transfer, page: requests.append((transfer, page)))
    probe.open("COM3")
    nonce = probe.pending
    transfer = "b" * 32
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1\n".encode())
    port.receive(f"DREAMPAD/1 PAGE_REQUEST {nonce} {transfer} 1\n".encode())
    assert not requests
    probe.capabilities = frozenset({"page-v1", "grid-20-v1", "page-nav-v1"})
    port.receive(f"DREAMPAD/1 PAGE_REQUEST {'0' * 32} {transfer} 1\n".encode())
    port.receive(f"DREAMPAD/1 PAGE_REQUEST {nonce} invalid 1\n".encode())
    port.receive(f"DREAMPAD/1 PAGE_REQUEST {nonce} {transfer} 10000\n".encode())
    assert not requests
    port.receive(f"DREAMPAD/1 PAGE_REQUEST {nonce} {transfer} 1\n".encode())
    assert requests == [(transfer, 1)]
    probe.close()
    app.processEvents()


def test_tile_press_requires_capability_current_nonce_and_valid_slot():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    presses = []
    probe.tile_pressed.connect(lambda transfer, slot: presses.append((transfer, slot)))
    probe.open("COM3")
    nonce = probe.pending
    transfer = "b" * 32
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1\n".encode())
    port.receive(f"DREAMPAD/1 TILE_PRESS {nonce} {transfer} 0\n".encode())
    assert not presses
    probe.capabilities = frozenset({"page-v1", "grid-20-v1", "tile-press-v1"})
    port.receive(f"DREAMPAD/1 TILE_PRESS {'0' * 32} {transfer} 0\n".encode())
    port.receive(f"DREAMPAD/1 TILE_PRESS {nonce} invalid 0\n".encode())
    port.receive(f"DREAMPAD/1 TILE_PRESS {nonce} {transfer} {PAGE_SIZE}\n".encode())
    port.receive(f"DREAMPAD/1 TILE_PRESS {nonce} {transfer} -1\n".encode())
    assert not presses
    port.receive(f"DREAMPAD/1 TILE_PRESS {nonce} {transfer} {PAGE_SIZE - 1}\n".encode())
    assert presses == [(transfer, PAGE_SIZE - 1)]
    probe.close()
    app.processEvents()


def test_long_press_and_tile_states_require_capabilities_and_current_session():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    events = []
    probe.tile_long_pressed.connect(lambda transfer, slot: events.append((transfer, slot)))
    probe.open("COM3")
    nonce = probe.pending
    transfer = "b" * 32
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 tile-long-v1 tile-state-v1\n".encode())
    assert f"DREAMPAD/1 TILE_EVENTS {nonce} 1\n".encode() in port.writes
    port.receive(f"DREAMPAD/1 TILE_LONG {'0' * 32} {transfer} 0\n".encode())
    port.receive(f"DREAMPAD/1 TILE_LONG {nonce} {transfer} 32\n".encode())
    assert not events
    port.receive(f"DREAMPAD/1 TILE_LONG {nonce} {transfer} 2\n".encode())
    assert events == [(transfer, 2)]
    assert probe.send_tile_state(transfer, 2, "READY")
    assert port.writes[-1] == f"DREAMPAD/1 TILE_STATE {nonce} {transfer} 2 READY\n".encode()
    with pytest.raises(ValueError):
        probe.send_tile_state(transfer, 32, "READY")
    probe.pending_transfer = (transfer, 0)
    assert not probe.send_tile_state(transfer, 2, "BUSY")
    probe.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_window_layout_capture_restore_and_confirmed_delete(tmp_path, monkeypatch):
    from dreampad.app import MainWindow
    from dreampad.window_layout import Window, load_layout

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    jobs = []
    monkeypatch.setattr("dreampad.app.QThreadPool", type("Pool", (), {
        "globalInstance": staticmethod(lambda: type("Queue", (), {"start": lambda self, job: jobs.append(job)})())
    }))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    window.list.setCurrentRow(1)
    button = Button("layout", "Layout", action_type="window_layout")
    assert window.update_buttons((button,))
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} "
                 "page-v1 grid-20-v1 tile-press-v1 tile-long-v1 tile-state-v1\n".encode())
    transfer = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0\n".encode())
    assert port.writes[-1].endswith(b" 0 EMPTY\n")
    press = f"DREAMPAD/1 TILE_PRESS {nonce} {transfer} 0\n".encode()
    long_press = f"DREAMPAD/1 TILE_LONG {nonce} {transfer} 0\n".encode()
    port.receive(press)
    assert not jobs
    window.enable_actions.setChecked(True)
    port.receive(press)
    assert jobs[-1].operation == "capture" and port.writes[-1].endswith(b" 0 BUSY\n")
    saved = Window("C:\\Editor.exe", "Editor", "Document", 10, 20, 800, 600, False)
    profile_id = window.profiles[1].id
    window.on_layout_finished(profile_id, button.id, "capture", [saved], [], "")
    assert load_layout(window.layout_path, profile_id, button.id) == [saved]
    assert port.writes[-1].endswith(b" 0 READY\n")
    port.receive(press)
    assert jobs[-1].operation == "restore"
    window.on_layout_finished(profile_id, button.id, "restore", 1, [], "")
    port.receive(long_press)
    assert port.writes[-1].endswith(b" 0 CONFIRM\n")
    assert load_layout(window.layout_path, profile_id, button.id) == [saved]
    port.receive(press)
    assert load_layout(window.layout_path, profile_id, button.id) is None
    assert port.writes[-1].endswith(b" 0 EMPTY\n")
    window.close()
    app.processEvents()


def test_stateful_actions_refuse_firmware_without_long_press(tmp_path):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.run_layout_action("profile", "button", "a" * 32, False)
    assert "update firmware" in window.button_event_status.text()
    assert not window.layout_path.exists()
    window.run_integration_action("profile", Button("button", "Plugin", action_type="integration"), False)
    assert "update firmware" in window.button_event_status.text()
    assert not window.integration_path.exists() and not window._integration_jobs
    window.close()
    app.processEvents()


@pytest.mark.parametrize("foreground", ["other.exe", "", None, "error"])
def test_installed_color_picker_works_on_displayed_profile_without_matching_foreground(
    tmp_path, monkeypatch, foreground,
):
    import importlib.util
    from dreampad.app import MainWindow
    from dreampad.plugin_install import install_package, installed_actions

    builder_path = Path(__file__).parent.parent / "marketplace" / "build_color_picker_package.py"
    spec = importlib.util.spec_from_file_location("color_picker_builder", builder_path)
    assert spec and spec.loader
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    profile_path = tmp_path / "profiles.json"
    install_package(builder.build_color_picker_package(), [], profile_path)
    picker = installed_actions(profile_path)[0].button

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    def foreground_executable():
        if foreground == "error":
            raise OSError("access denied")
        return foreground

    monkeypatch.setattr("dreampad.app.foreground_executable", foreground_executable)
    calls = []
    window = MainWindow(profile_path)
    window.timer.stop()
    window.auto_usb_timer.stop()
    monkeypatch.setattr(window, "run_integration_action", lambda *args: calls.append(args))
    port.opened = True
    window.device_probe.connected = True
    window.device_probe.capabilities = frozenset({"tile-press-v1"})
    profile = window.profiles[1]

    window.execute_device_button(profile, picker, "a" * 32)
    assert not calls
    window.enable_actions.setChecked(True)
    window.execute_device_button(profile, picker, "a" * 32)
    assert calls == [(profile.id, picker, False)]

    other = replace(picker, script_path=str(tmp_path / "other.py"))
    window.execute_device_button(profile, other, "a" * 32)
    assert len(calls) == 1
    expected = ("cannot check foreground application" if foreground == "error" else
                "not active" if foreground else "no foreground application")
    assert expected in window.button_event_status.text()
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_website_button_requires_opt_in_and_current_configuration(tmp_path, monkeypatch):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    opened = []
    monkeypatch.setattr("dreampad.app.open_website", opened.append)
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    window.list.setCurrentRow(1)
    button = Button("web", "Website", action_type="website", url="https://example.com")
    assert window.update_buttons((button,))
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 tile-press-v1\n".encode())
    transfer = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0\n".encode())
    press = f"DREAMPAD/1 TILE_PRESS {nonce} {transfer} 0\n".encode()
    port.receive(press)
    assert not opened
    window.enable_actions.setChecked(True)
    port.receive(press)
    assert opened == ["https://example.com"]
    profile = window.profiles[1]
    window.profiles[1] = replace(profile, buttons=(replace(button, url="https://other.example"),))
    port.receive(press)
    assert len(opened) == 1 and "changed" in window.button_event_status.text()
    window.close()
    app.processEvents()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows integration scripts")
@pytest.mark.usefixtures("connected_page_edits")
def test_integration_button_executes_real_script_and_persists_both_events(tmp_path, monkeypatch):
    from PySide6.QtCore import QEventLoop, QTimer
    from dreampad.app import MainWindow
    from dreampad.integration import load_state

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    icon = QImage(16, 16, QImage.Format.Format_ARGB32)
    icon.fill(QColor("blue"))
    assert icon.save(str(tmp_path / "dynamic.png"))
    script = tmp_path / "counter.py"
    script.write_text(
        "import json, sys\n"
        "request = json.load(sys.stdin)\n"
        "count = request['state'].get('count', 0) + 1 if request['event'] == 'press' else 0\n"
        "print(json.dumps({'state': {'count': count}, 'badge': 'READY', 'icon': 'dynamic.png'}))\n",
        encoding="utf-8",
    )
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    window.list.setCurrentRow(1)
    button = Button("counter", "Counter", action_type="integration", script_path=str(script))
    assert window.update_buttons((button,))
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} "
                 "page-v1 grid-20-v1 tile-press-v1 tile-long-v1 tile-state-v1\n".encode())
    transfer = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0\n".encode())
    window.enable_actions.setChecked(True)
    refreshed = []
    monkeypatch.setattr(window, "send_profile_page",
                        lambda profile, index: refreshed.append(window.device_page_buttons(profile, index)))
    key = (window.profiles[1].id, button.id)
    for event, expected in (("TILE_PRESS", 1), ("TILE_LONG", 0)):
        port.receive(f"DREAMPAD/1 {event} {nonce} {transfer} 0\n".encode())
        job = window._integration_jobs[key]
        loop = QEventLoop()
        job.finished.connect(loop.quit)
        QTimer.singleShot(10000, loop.quit)
        loop.exec()
        assert key not in window._integration_jobs
        assert load_state(window.integration_path, *key) == ({"count": expected}, "READY")
    assert len(refreshed) == 2
    assert all(buttons[0].icon == "dynamic.png" and buttons[0].name == "" for buttons in refreshed)
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_device_request_sends_next_page_and_persists_selection(tmp_path, monkeypatch):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    profile = replace(
        window.profiles[1], pages=(Page("CAD", (None,) * PAGE_SIZE), Page("Sketch", (None,) * PAGE_SIZE))
    )
    profiles = window.profiles.copy()
    profiles[1] = profile
    assert window.persist(profiles, 1)
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 page-nav-v1\n".encode())
    window.send_selected_page()
    first_transfer = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {first_transfer} 0\n".encode())
    port.receive(f"DREAMPAD/1 PAGE_REQUEST {nonce} {first_transfer} 1\n".encode())
    assert window.page_selector.currentIndex() == 1
    second_transfer = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    assert any(f"PAGE_BEGIN {nonce} {second_transfer} 1 2".encode() in frame for frame in port.writes)
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {second_transfer} 1\n".encode())
    saved = json.loads((tmp_path / "profiles.json").read_text(encoding="utf-8"))
    assert saved["profiles"][1]["selected_page_index"] == 1
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_hidden_navigation_processes_page_ack_before_editor_refresh(tmp_path, monkeypatch):
    import dreampad.app as app_module
    from PySide6.QtWidgets import QSystemTrayIcon
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr(app_module, "DeviceProbe", lambda parent: DeviceProbe(parent, port))
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    button = Button("fit", "Fit")
    profile = replace(window.profiles[1], buttons=(button,), pages=(
        Page("CAD", (None,) * PAGE_SIZE), Page("Sketch", ("fit",) + (None,) * (PAGE_SIZE - 1)),
    ))
    profiles = window.profiles.copy()
    profiles[1] = profile
    assert window.persist(profiles, 1)
    window.show()
    app.processEvents()
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 page-nav-v1\n".encode())
    window.send_selected_page()
    first = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {first} 0\n".encode())
    window.hide_to_tray()
    icon_calls = []
    original_load_icon = app_module.load_icon

    def load_icon(*args, **kwargs):
        icon_calls.append(args[0])
        return original_load_icon(*args, **kwargs)

    monkeypatch.setattr(app_module, "load_icon", load_icon)
    port.receive(f"DREAMPAD/1 PAGE_REQUEST {nonce} {first} 1\n".encode())
    second = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {second} 1\n".encode())
    assert probe.pending_transfer is None
    assert window._displayed_page[0] == second
    assert window._editor_preview_dirty and not icon_calls
    window.restore_window()
    assert icon_calls
    assert window.buttons.item(0).text() == "Fit"
    window.quit_from_tray()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_received_tile_press_updates_diagnostic_without_executing_shortcut(tmp_path, monkeypatch):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    window.list.setCurrentRow(1)
    window.update_buttons((Button("fit", "Fit", shortcut="Ctrl+F"),))
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 tile-press-v1\n".encode())
    window.send_selected_page()
    transfer_id = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer_id} 0\n".encode())
    port.receive(f"DREAMPAD/1 TILE_PRESS {nonce} {transfer_id} 0\n".encode())
    assert "FreeCAD" in window.button_event_status.text()
    assert "Fit" in window.button_event_status.text()
    assert "no action executed" in window.button_event_status.text()
    window.close()
    app.processEvents()


def test_default_home_actions_obey_opt_in_and_open_requested_folder(tmp_path, monkeypatch):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "explorer.exe")
    shortcuts, folders = [], []
    monkeypatch.setattr("dreampad.app.send_shortcut", shortcuts.append)
    monkeypatch.setattr("dreampad.app.open_system_folder", folders.append)
    monkeypatch.setattr("dreampad.app.get_system_volume", lambda: (50, False))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 tile-press-v1 clock-v1 home-v1\n".encode())
    window.send_selected_page()
    transfer_id = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer_id} 0\n".encode())
    press = lambda slot: port.receive(f"DREAMPAD/1 TILE_PRESS {nonce} {transfer_id} {slot}\n".encode())
    press(0)
    assert not folders
    window.enable_actions.setChecked(True)
    press(0)
    press(1)
    press(2)
    assert shortcuts == []
    assert folders == ["this_pc", "documents", "downloads"]
    window.close()
    app.processEvents()


def test_home_volume_sync_precedes_overdue_ping_after_page_transfer(tmp_path, monkeypatch):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    monkeypatch.setattr("dreampad.app.get_system_volume", lambda: (35, False))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 home-v1\n".encode())
    window.send_selected_page()
    transfer = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    probe.sent_at -= 2
    port.writes.clear()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0\n".encode())
    volume = f"DREAMPAD/1 VOLUME {nonce} {transfer} 35 0 0\n".encode()
    ping_index = next(i for i, frame in enumerate(port.writes) if b" PING " in frame)
    assert volume in port.writes[:ping_index]
    assert f"DREAMPAD/1 VOLUME_MUTE_READY {nonce} {transfer}\n".encode() in port.writes[:ping_index]
    window.close()
    app.processEvents()


def test_home_volume_requires_current_enabled_active_page(tmp_path, monkeypatch):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "explorer.exe")
    monkeypatch.setattr("dreampad.app.get_system_volume", lambda: (35, False))
    changed = []
    mute_changes = []
    monkeypatch.setattr("dreampad.app.set_system_volume", changed.append)
    monkeypatch.setattr("dreampad.app.set_system_mute", mute_changes.append)
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 tile-press-v1 clock-v1 home-v1\n".encode())
    window.send_selected_page()
    transfer = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0\n".encode())
    assert any(frame.endswith(b" 35 0 0\n") and b" VOLUME " in frame for frame in port.writes)
    assert any(frame == f"DREAMPAD/1 VOLUME_MUTE_READY {nonce} {transfer}\n".encode() for frame in port.writes)
    def request(token, page, value):
        port.receive(f"DREAMPAD/1 VOLUME_SET {token} {page} {value}\n".encode())
    def mute(token, page, value):
        port.receive(f"DREAMPAD/1 VOLUME_MUTE {token} {page} {value}\n".encode())
    request(nonce, transfer, 65)
    mute(nonce, transfer, 1)
    assert not changed
    assert not mute_changes
    window.enable_actions.setChecked(True)
    request("0" * 32, transfer, 65)
    request(nonce, "0" * 32, 65)
    request(nonce, transfer, 101)
    mute("0" * 32, transfer, 1)
    mute(nonce, "0" * 32, 1)
    mute(nonce, transfer, 2)
    assert not changed
    assert not mute_changes
    request(nonce, transfer, 65)
    mute(nonce, transfer, 1)
    mute(nonce, transfer, 0)
    assert changed == [65]
    assert mute_changes == [True, False]
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    request(nonce, transfer, 70)
    mute(nonce, transfer, 1)
    assert changed == [65]
    assert mute_changes == [True, False]
    window.close()
    app.processEvents()


def test_home_encoding_rejects_hidden_positions():
    page = Page("Home", (None,) * 10 + ("hidden",) + (None,) * (PAGE_SIZE - 11))
    with pytest.raises(ValueError, match="ten positions"):
        encode_page_frames("a" * 32, "b" * 32, 0, 1, page, (Button("hidden", "Hidden"),), home=True)
    page = Page("Home", ("visible",) + (None,) * (PAGE_SIZE - 1))
    frames = encode_page_frames("a" * 32, "b" * 32, 0, 1, page, (Button("visible", "App"),), home=True)
    assert frames[0].endswith(b"486f6d65 H\n")


def test_home_requires_firmware_capability_and_syncs_date(monkeypatch):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    errors = []
    probe.page_send_error.connect(errors.append)
    monkeypatch.setattr("dreampad.device_probe.time.strftime", lambda _fmt: "2026-12-17")
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1\n".encode())
    page = Page("Home", (None,) * PAGE_SIZE)
    probe.send_page(page, 0, 1, (), home=True)
    assert "does not support Home" in errors[-1]
    probe.poll()
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 home-v1\n".encode())
    assert f"DREAMPAD/1 DATE {nonce} 2026-12-17\n".encode() in port.writes
    probe.close()
    app.processEvents()


def test_health_frames_include_mount_paths_and_availability():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 health-v1\n".encode())
    port.writes.clear()
    sample = HealthSample(42.5, (2 * 1048576, 4 * 1048576),
                          (("C:\\Mount\\", 1048576, 4 * 1048576),), None, (1024, 2048))
    probe.send_health("a" * 32, frozenset({"cpu", "ram", "disk", "gpu", "network"}), sample)
    lines = port.writes[-1].decode("ascii").splitlines()
    assert lines[0].endswith(" 31 27 425 2 4 0 0 1 2 1")
    assert lines[1].endswith(" 0 433a5c4d6f756e745c 1 4")
    assert all(len(line) <= 512 for line in lines)
    with pytest.raises(ValueError, match="mount point"):
        probe.send_health("a" * 32, frozenset({"disk"}),
                          HealthSample(None, None, (("a" * 129, 1, 2),), None, None))
    probe.close()
    app.processEvents()


def test_device_health_options_are_capability_gated_and_transaction_bound():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 health-v1\n".encode())
    port.writes.clear()
    probe.send_device_health("a" * 32, frozenset({"cpu", "sd"}))
    assert not port.writes
    probe.capabilities = probe.capabilities | {"device-health-v1"}
    probe.send_device_health("a" * 32, frozenset({"cpu", "sd"}))
    assert port.writes[-1] == f"DREAMPAD/1 DEVICE_HEALTH {nonce} {'a' * 32} 5\n".encode()
    with pytest.raises(ValueError):
        probe.send_device_health("invalid", frozenset({"cpu"}))
    with pytest.raises(ValueError):
        probe.send_device_health("a" * 32, frozenset({"unknown"}))
    probe.close()
    app.processEvents()


def test_display_brightness_ignores_stale_nonce_and_waits_for_matching_ack():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"display-dim-v1"})
    values = []
    probe.display_brightness_changed.connect(values.append)
    probe.set_display_brightness(45)
    assert port.writes[-1] == f"DREAMPAD/1 DISPLAY_BRIGHTNESS {'a' * 32} 45\n".encode()
    probe.handle_line(f"DREAMPAD/1 DISPLAY_BRIGHTNESS_STATE {'b' * 32} 45".encode())
    assert probe.pending_display_brightness is not None and not values
    probe.handle_line(f"DREAMPAD/1 DISPLAY_BRIGHTNESS_STATE {'a' * 32} 80".encode())
    assert probe.pending_display_brightness is not None
    probe.handle_line(f"DREAMPAD/1 DISPLAY_BRIGHTNESS_STATE {'a' * 32} 45".encode())
    assert probe.pending_display_brightness is None
    assert values == [80, 45]
    with pytest.raises(ValueError):
        probe.set_display_brightness(19)
    probe.close()
    app.processEvents()


def test_health_sampling_starts_after_ack_and_stops_before_page_transfer(tmp_path, monkeypatch):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    calls = []
    monkeypatch.setattr(window.health_sampler, "start", lambda enabled: calls.append(("start", enabled)))
    monkeypatch.setattr(window.health_sampler, "stop", lambda: calls.append(("stop",)))
    probe = window.device_probe
    window.page_selector.setCurrentIndex(1)
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 health-v1 home-v1\n".encode())
    transfer_id = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {'f' * 32} 1\n".encode())
    assert not any(call[0] == "start" for call in calls)
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer_id} 1\n".encode())
    assert calls[-1][0] == "start"
    window.page_selector.setCurrentIndex(0)
    assert calls[-1][0] == "stop"
    probe.page_send_error.emit("Transfer failed")
    assert window._displayed_page is None
    window.close()
    app.processEvents()


def test_manual_profile_menu_rejects_stale_revision_and_switches(tmp_path, monkeypatch):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 home-v1 profile-menu-v1\n".encode())
    transfer = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0\n".encode())
    port.receive(f"DREAMPAD/1 PROFILE_LIST_REQUEST {nonce} {transfer} 0\n".encode())
    snapshot = window._profile_menu_snapshot
    assert snapshot is not None
    revision = snapshot[1]
    assert b"PROFILE_LIST" in port.writes[-1] and b"PROFILE_ITEM" in port.writes[-1]
    port.receive(f"DREAMPAD/1 PROFILE_SELECT {nonce} {transfer} {'f' * 32} 1\n".encode())
    assert window.list.currentRow() == 0
    port.receive(f"DREAMPAD/1 PROFILE_SELECT {nonce} {transfer} {revision} 1\n".encode())
    assert window.list.currentRow() == 1
    assert probe.pending_transfer is not None
    window.close()
    app.processEvents()


@pytest.mark.parametrize("editor_already_selected", [False, True])
def test_device_profile_menu_overrides_automatic_display_until_foreground_changes(
    tmp_path, monkeypatch, editor_already_selected
):
    from dreampad.app import MainWindow
    from dreampad.profiles import Profile

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    foreground = ["homeapp.exe"]
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: foreground[0])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    home = Profile("home", "Home", ("homeapp.exe",))
    target = Profile("cad", "CAD", ("cad.exe",))
    window.profiles = [home, target]
    window.refresh(0)
    window.update_foreground()
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 home-v1 profile-menu-v1\n".encode())

    def acknowledge():
        transfer = probe.pending_transfer[0]
        while probe.pending_frames:
            probe.send_next_frame()
        port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0\n".encode())
        return transfer

    transfer = acknowledge()
    assert any(f"PROFILE_META {nonce} {transfer} 1 ".encode() in write for write in port.writes)
    if editor_already_selected:
        window.list.setCurrentRow(1)
    port.receive(f"DREAMPAD/1 PROFILE_LIST_REQUEST {nonce} {transfer} 0\n".encode())
    snapshot = window._profile_menu_snapshot
    assert snapshot is not None
    port.receive(f"DREAMPAD/1 PROFILE_SELECT {nonce} {transfer} {'f' * 32} 1\n".encode())
    assert probe.pending_transfer is None
    port.receive(f"DREAMPAD/1 PROFILE_SELECT {nonce} {transfer} {snapshot[1]} 1\n".encode())
    assert probe.pending_transfer is not None
    assert window._navigation_override == (target.id, home.id)
    acknowledge()
    assert window._displayed_page[1][0] == target.id
    window.update_foreground()
    assert probe.pending_transfer is None
    foreground[0] = "cad.exe"
    window.update_foreground()
    assert window._navigation_override is None
    foreground[0] = "homeapp.exe"
    window.update_foreground()
    assert probe.pending_transfer is not None
    acknowledge()
    assert window._displayed_page[1][0] == home.id
    window.close()
    app.processEvents()


def test_automatic_device_profile_menu_preserves_unsaved_edits(tmp_path, monkeypatch):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "explorer.exe")
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.update_foreground()
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 home-v1 profile-menu-v1\n".encode())
    transfer = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0\n".encode())
    port.receive(f"DREAMPAD/1 PROFILE_LIST_REQUEST {nonce} {transfer} 0\n".encode())
    snapshot = window._profile_menu_snapshot
    assert snapshot is not None
    window.name.setText("Unsaved")
    port.receive(f"DREAMPAD/1 PROFILE_SELECT {nonce} {transfer} {snapshot[1]} 1\n".encode())
    assert window.list.currentRow() == 0
    assert window.name.text() == "Unsaved"
    assert probe.pending_transfer is None
    assert "Save or restore" in window.page_transfer_status.text()
    window.name.setText(window.profiles[0].name)
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_disabled_profile_is_not_sent_executed_or_listed(tmp_path, monkeypatch):
    from dreampad.app import MainWindow, display_page_key

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    executed = []
    monkeypatch.setattr("dreampad.app.send_shortcut", executed.append)
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.list.setCurrentRow(1)
    button = Button("shortcut", "Action", shortcut="Ctrl+A")
    assert window.update_buttons((button,))
    profile = window.profiles[1]
    window._displayed_page = ("a" * 32, display_page_key(profile, 0), len(profile.pages))
    window.profile_enabled.setChecked(False)
    assert not window.profiles[1].enabled
    assert not load(tmp_path / "profiles.json")[1].enabled
    assert window._displayed_page is None
    window._displayed_page = ("a" * 32, display_page_key(profile, 0), len(profile.pages))
    window.on_device_tile_pressed("a" * 32, 0)
    assert not executed and "changed" in window.button_event_status.text()
    window.send_selected_page()
    assert "disabled" in window.page_transfer_status.text()
    window._displayed_page = None

    window.auto_send_profile.setChecked(False)
    window.list.setCurrentRow(0)
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 home-v1 profile-menu-v1\n".encode())
    transfer = probe.pending_transfer[0]
    window.list.setCurrentRow(2)
    window.profile_enabled.setChecked(False)
    assert window.profile_enabled.isChecked()
    assert "Wait" in window.page_transfer_status.text()
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0\n".encode())
    if probe.pending_transfer is not None:
        next_transfer = probe.pending_transfer[0]
        while probe.pending_frames:
            probe.send_next_frame()
        port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {next_transfer} 0\n".encode())
    active_transfer = window._displayed_page[0]
    window.on_profile_list_requested(active_transfer, 0)
    snapshot = window._profile_menu_snapshot
    assert snapshot is not None
    assert profile.id not in [identifier for identifier, _ in snapshot[2]]
    assert snapshot[2][1][0] == window.profiles[2].id
    window.on_device_profile_requested(active_transfer, snapshot[1], 1)
    assert window.list.currentRow() == 2
    window.close()
    app.processEvents()


def test_disabling_displayed_profile_sends_fallback_or_empty_page(tmp_path, monkeypatch):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "explorer.exe")
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 home-v1\n".encode())

    def acknowledge():
        transfer = probe.pending_transfer[0]
        while probe.pending_frames:
            probe.send_next_frame()
        port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0\n".encode())

    acknowledge()
    assert window._displayed_page[1][0] == window.profiles[0].id
    window.profile_enabled.setChecked(False)
    assert probe.pending_transfer is not None
    assert window._pending_display_page[1][0] == window.profiles[1].id
    acknowledge()
    assert window._displayed_page[1][0] == window.profiles[1].id
    for row in range(2, len(window.profiles)):
        window.list.setCurrentRow(row)
        if probe.pending_transfer is not None:
            acknowledge()
        window.profile_enabled.setChecked(False)
        if probe.pending_transfer is not None:
            acknowledge()
    window.list.setCurrentRow(1)
    if probe.pending_transfer is not None:
        acknowledge()
    window.profile_enabled.setChecked(False)
    assert not any(profile.enabled for profile in window.profiles)
    assert probe.pending_transfer is not None and window._pending_display_page is None
    assert b"No enabled profile".hex().encode() in b"".join(port.writes)
    acknowledge()
    window.profile_enabled.setChecked(True)
    assert load(tmp_path / "profiles.json")[1].enabled
    assert probe.pending_transfer is not None
    acknowledge()
    assert window._displayed_page[1][0] == window.profiles[1].id
    window.close()
    app.processEvents()


def test_disabling_active_profile_automatically_sends_home(tmp_path, monkeypatch):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.update_foreground()
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 home-v1\n".encode())
    transfer = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0\n".encode())
    assert window._displayed_page[1][0] == window.profiles[1].id
    assert window.list.currentRow() == 1
    window.profile_enabled.setChecked(False)
    assert window.foreground_profile.id == window.profiles[0].id
    assert window._pending_display_page[1][0] == window.profiles[0].id
    transfer = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0\n".encode())
    assert window._displayed_page[1][0] == window.profiles[0].id
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_profile_can_disable_focus_switch_without_disabling_manual_use(tmp_path, monkeypatch):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    foreground = ["explorer.exe"]
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: foreground[0])
    actions = []
    monkeypatch.setattr("dreampad.app.send_shortcut", actions.append)
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.list.setCurrentRow(1)
    assert window.update_buttons((Button("a", "Action", shortcut="Ctrl+A"),))
    window.name.setText("Unsaved")
    window.profile_auto_switch.setChecked(False)
    assert window.name.text() == "Unsaved"
    assert not load(tmp_path / "profiles.json")[1].auto_switch
    window.name.setText(window.profiles[1].name)
    window.list.setCurrentRow(0)
    window.update_foreground()
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 home-v1 tile-press-v1\n".encode())

    def acknowledge():
        transfer = probe.pending_transfer[0]
        while probe.pending_frames:
            probe.send_next_frame()
        port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0\n".encode())
        return transfer

    acknowledge()
    foreground[0] = "freecad.exe"
    window.update_foreground()
    assert window.foreground_profile.id == window.profiles[1].id
    assert window.list.currentRow() == 0
    assert window._displayed_page[1][0] == window.profiles[0].id
    assert probe.pending_transfer is None
    window.auto_send_profile.setChecked(False)
    window.list.setCurrentRow(1)
    assert probe.pending_transfer is not None
    window.profile_auto_switch.setChecked(True)
    assert not window.profile_auto_switch.isChecked()
    assert "Wait" in window.page_transfer_status.text()
    transfer = acknowledge()
    window.enable_actions.setChecked(True)
    port.receive(f"DREAMPAD/1 TILE_PRESS {nonce} {transfer} 0\n".encode())
    assert actions == ["Ctrl+A"]
    window.auto_send_profile.setChecked(True)
    assert probe.pending_transfer is None
    foreground[0] = "explorer.exe"
    window.update_foreground()
    assert probe.pending_transfer is not None
    acknowledge()
    assert window._displayed_page[1][0] == window.profiles[0].id
    foreground[0] = "freecad.exe"
    window.update_foreground()
    assert probe.pending_transfer is None
    window.list.setCurrentRow(1)
    window.profile_auto_switch.setChecked(True)
    assert load(tmp_path / "profiles.json")[1].auto_switch
    assert probe.pending_transfer is not None
    acknowledge()
    window.close()
    app.processEvents()


@pytest.mark.parametrize(("grid_capability", "page_size"), [(False, 6), (True, 8)])
def test_profile_menu_page_size_and_last_item_selection(tmp_path, monkeypatch, grid_capability, page_size):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    capability = " profile-grid-v1" if grid_capability else ""
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 home-v1 profile-menu-v1{capability}\n".encode())
    transfer = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0\n".encode())
    port.receive(f"DREAMPAD/1 PROFILE_LIST_REQUEST {nonce} {transfer} 0\n".encode())
    snapshot = window._profile_menu_snapshot
    assert snapshot is not None and snapshot[3:] == (0, page_size)
    frames = port.writes[-1].decode("ascii").splitlines()
    assert frames[0].endswith(f" 0 {page_size} {len(window.profiles)}")
    assert len(frames) == page_size + 1
    assert frames[-1].split()[5] == str(page_size - 1)
    port.receive(f"DREAMPAD/1 PROFILE_LIST_REQUEST {nonce} {transfer} {page_size}\n".encode())
    snapshot = window._profile_menu_snapshot
    assert snapshot is not None and snapshot[3] == page_size
    last = len(window.profiles) - 1
    port.receive(f"DREAMPAD/1 PROFILE_SELECT {nonce} {transfer} {snapshot[1]} {last}\n".encode())
    assert window.list.currentRow() == last
    window.close()
    app.processEvents()


def test_home_request_selects_moved_default_home_and_rejects_stale_requests(tmp_path, monkeypatch):
    from dataclasses import replace
    from dreampad.app import MainWindow
    from dreampad.profiles import load, save

    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    profiles = load(path)
    default = profiles[0]
    profiles[0] = replace(default, pages=(default.pages[1], default.pages[0]), selected_page_index=0)
    save(path, profiles)
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    window = MainWindow(path)
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    window.list.setCurrentRow(1)
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 home-v1 profile-menu-v1 home-nav-v1\n".encode())
    transfer = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0\n".encode())
    port.receive(f"DREAMPAD/1 HOME_REQUEST {'0' * 32} {transfer}\n".encode())
    port.receive(f"DREAMPAD/1 HOME_REQUEST {nonce} {'f' * 32}\n".encode())
    assert window.list.currentRow() == 1
    window.name.setText("Unsaved")
    port.receive(f"DREAMPAD/1 HOME_REQUEST {nonce} {transfer}\n".encode())
    assert window.list.currentRow() == 1 and window.name.text() == "Unsaved"
    assert load(path)[0].selected_page_index == 1
    assert probe.pending_transfer is not None
    assert window._pending_display_page[1][:2] == (profiles[0].id, 1)
    home_transfer = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {home_transfer} 1\n".encode())
    window.update_foreground()
    assert probe.pending_transfer is None and window.name.text() == "Unsaved"
    window.close()
    app.processEvents()


def test_home_request_requires_capability(tmp_path, monkeypatch):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    window.list.setCurrentRow(1)
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 home-v1 profile-menu-v1\n".encode())
    transfer = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0\n".encode())
    port.receive(f"DREAMPAD/1 HOME_REQUEST {nonce} {transfer}\n".encode())
    assert window.list.currentRow() == 1
    assert probe.pending_transfer is None
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_device_page_menu_paginates_and_rejects_stale_selection(tmp_path, monkeypatch):
    from dreampad.app import MainWindow, display_page_key

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    window.list.setCurrentRow(1)
    profile = window.profiles[1]
    pages = tuple(Page(f"Page {i + 1}", (None,) * PAGE_SIZE) for i in range(10))
    assert window.persist_current_profile(replace(profile, pages=pages))
    profile = window.profiles[1]
    probe = window.device_probe
    port.opened = True
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"page-v1", "grid-20-v1", "page-menu-v1", "profile-menu-v1"})
    transfer = "b" * 32
    window._displayed_page = (transfer, display_page_key(profile, 0), len(pages))
    port.receive(f"DREAMPAD/1 PAGE_LIST_REQUEST {'a' * 32} {transfer} 8\n".encode())
    snapshot = window._page_menu_snapshot
    assert snapshot is not None and snapshot[4:] == (8, 2)
    assert b" PAGE_LIST " in port.writes[-1] and b" PAGE_ITEM " in port.writes[-1]
    sent = []
    monkeypatch.setattr(window, "send_profile_page", lambda current, index: sent.append((current.id, index)))
    port.receive(f"DREAMPAD/1 PAGE_SELECT {'a' * 32} {transfer} {'f' * 32} 9\n".encode())
    assert not sent
    port.receive(f"DREAMPAD/1 PAGE_SELECT {'a' * 32} {transfer} {snapshot[1]} 7\n".encode())
    assert not sent
    changed_pages = (*profile.pages[:9], replace(profile.pages[9], name="Changed"))
    window.profiles[1] = replace(profile, pages=changed_pages)
    port.receive(f"DREAMPAD/1 PAGE_SELECT {'a' * 32} {transfer} {snapshot[1]} 9\n".encode())
    assert not sent
    window.profiles[1] = profile
    port.receive(f"DREAMPAD/1 PAGE_SELECT {'a' * 32} {transfer} {snapshot[1]} 9\n".encode())
    assert sent == [(profile.id, 9)]
    assert window.profiles[1].selected_page_index == 9
    assert load(window.path)[1].selected_page_index == 9
    window.close()
    app.processEvents()


def test_twenty_button_pages_reject_older_firmware():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = DeviceProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"page-v1"})
    errors = []
    probe.page_send_error.connect(errors.append)
    probe.send_page(Page("Page", (None,) * PAGE_SIZE), 0, 1, ())
    assert probe.pending_transfer is None and not port.writes
    assert errors == ["Connected firmware does not support the 20-button layout; update the firmware."]
    probe.close()
    app.processEvents()


def test_home_in_auto_mode_waits_for_focus_change_and_allows_manual_choice(tmp_path, monkeypatch):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    executable = ["freecad.exe"]
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: executable[0])
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.update_foreground()
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 home-v1 home-nav-v1\n".encode())

    def acknowledge(index):
        transfer = probe.pending_transfer[0]
        while probe.pending_frames:
            probe.send_next_frame()
        port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} {index}\n".encode())
        return transfer

    transfer = acknowledge(0)
    assert window._displayed_page[1][0] == window.profiles[1].id
    window.name.setText("Unsaved")
    port.receive(f"DREAMPAD/1 HOME_REQUEST {nonce} {transfer}\n".encode())
    assert window._pending_display_page[1][:2] == (window.profiles[0].id, 0)
    acknowledge(0)
    window.update_foreground()
    assert probe.pending_transfer is None
    assert window._displayed_page[1][0] == window.profiles[0].id
    assert window.name.text() == "Unsaved"

    executable[0] = "unknown.exe"
    window.update_foreground()
    assert window._navigation_override is None and probe.pending_transfer is None
    executable[0] = "freecad.exe"
    window.update_foreground()
    assert window._pending_display_page[1][0] == window.profiles[1].id
    transfer = acknowledge(0)
    port.receive(f"DREAMPAD/1 HOME_REQUEST {nonce} {transfer}\n".encode())
    acknowledge(0)

    executable[0] = "unknown.exe"
    window.update_foreground()
    window.list.itemClicked.emit(window.list.item(1))
    assert window._pending_display_page[1][0] == window.profiles[1].id
    acknowledge(0)
    window.update_foreground()
    assert probe.pending_transfer is None
    assert window._displayed_page[1][0] == window.profiles[1].id
    window.close()
    app.processEvents()


def test_home_request_on_same_profile_preserves_selection_if_save_fails(tmp_path, monkeypatch):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    window.page_selector.setCurrentIndex(1)
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 health-v1 home-v1 home-nav-v1\n".encode())
    transfer = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 1\n".encode())
    with monkeypatch.context() as patch:
        def fail_save(*args):
            raise OSError("disk unavailable")
        patch.setattr("dreampad.app.save", fail_save)
        port.receive(f"DREAMPAD/1 HOME_REQUEST {nonce} {transfer}\n".encode())
        assert window.page_selector.currentIndex() == 1
        assert "disk unavailable" in window.page_transfer_status.text()
    port.receive(f"DREAMPAD/1 HOME_REQUEST {nonce} {transfer}\n".encode())
    assert window.page_selector.currentIndex() == 0
    assert window.profiles[0].selected_page_index == 0
    assert probe.pending_transfer is not None
    window.close()
    app.processEvents()


def test_profile_menu_defers_heartbeat_and_rejects_unsaved_or_disabled_selection(tmp_path, monkeypatch):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 home-v1 profile-menu-v1\n".encode())
    transfer = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0\n".encode())
    probe.poll()
    heartbeat = probe.pending
    port.receive(f"DREAMPAD/1 PROFILE_LIST_REQUEST {nonce} {transfer} 6\n".encode())
    assert window._profile_list_deferred == (transfer, 6)
    port.receive(f"DREAMPAD/1 PONG {heartbeat}\nDREAMPAD/1 CAPS {heartbeat} page-v1 grid-20-v1 home-v1 profile-menu-v1\n".encode())
    snapshot = window._profile_menu_snapshot
    assert snapshot is not None and snapshot[3] == 6 and snapshot[4] > 0
    window.name.setText("Unsaved")
    port.receive(f"DREAMPAD/1 PROFILE_SELECT {heartbeat} {transfer} {snapshot[1]} 6\n".encode())
    assert window.list.currentRow() == 0 and window.name.text() == "Unsaved"
    window.name.setText(window.profiles[0].name)
    window.on_profile_list_requested(transfer, 6)
    snapshot = window._profile_menu_snapshot
    assert snapshot is not None
    window.auto_send_profile.setChecked(True)
    window.on_device_profile_requested(transfer, snapshot[1], 6)
    assert window.list.currentRow() == 0
    probe.close()
    assert window._profile_menu_snapshot is None and window._profile_list_deferred is None
    window.close()
    app.processEvents()


def test_manual_selection_queues_latest_profile_while_busy(tmp_path, monkeypatch):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 home-v1\n".encode())
    first = probe.pending_transfer[0]
    window.list.setCurrentRow(1)
    window.list.setCurrentRow(2)
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {first} 0\n".encode())
    assert probe.pending_transfer is not None
    assert window._pending_display_page[1][0] == window.profiles[2].id
    window.close()
    app.processEvents()


def test_reordered_special_pages_require_updated_firmware():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    errors = []
    probe.page_send_error.connect(errors.append)
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 health-v1 home-v1\n".encode())
    health = Page("Health", (None,) * PAGE_SIZE, "health")
    probe.send_page(health, 0, 2, ())
    assert probe.pending_transfer is None and "reordered" in errors[-1]
    probe.capabilities = probe.capabilities | {"profile-menu-v1"}
    probe.send_page(health, 0, 2, ())
    assert probe.pending_transfer is not None
    assert port.writes[-1].endswith(b" M\n")
    probe.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_executable_action_is_opt_in_and_rejects_stale_configuration(tmp_path, monkeypatch):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    executable = tmp_path / "Program.exe"
    executable.touch()
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    focused = []
    running = [False]
    def activate(path, base):
        if running[0]:
            focused.append((path, base))
        return running[0]
    monkeypatch.setattr("dreampad.app.activate_running_application", activate)
    launched = []
    monkeypatch.setattr("dreampad.app.subprocess.Popen", lambda command, **kwargs: launched.append((command, kwargs)))
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    window.list.setCurrentRow(1)
    button = Button("launch", "Launch", action_type="application", application_path=executable.name)
    assert window.update_buttons((button,))
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 tile-press-v1\n".encode())
    window.send_selected_page()
    transfer_id = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer_id} 0\n".encode())
    press = f"DREAMPAD/1 TILE_PRESS {nonce} {transfer_id} 0\n".encode()
    port.receive(press)
    assert not launched
    window.enable_actions.setChecked(True)
    port.receive(press)
    assert len(launched) == 1
    assert launched[0][0] == [str(executable)]
    assert launched[0][1]["cwd"] == tmp_path and launched[0][1]["shell"] is False
    running[0] = True
    port.receive(press)
    assert focused == [(executable.name, tmp_path)] and len(launched) == 1
    def activation_error(path, base):
        raise OSError("foreground denied")
    monkeypatch.setattr("dreampad.app.activate_running_application", activation_error)
    port.receive(press)
    assert len(launched) == 1 and "foreground denied" in window.button_event_status.text()
    profile = window.profiles[1]
    window.profiles[1] = replace(profile, buttons=(replace(button, application_path="other.exe"),))
    port.receive(press)
    assert len(launched) == 1 and "changed" in window.button_event_status.text()
    window.close()
    app.processEvents()


@pytest.mark.parametrize("kind", ["folder", "application"])
@pytest.mark.usefixtures("connected_page_edits")
def test_folder_and_link_actions_require_opt_in(tmp_path, monkeypatch, kind):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    shortcut = tmp_path / "Application.lnk"
    shortcut.touch()
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    calls = []
    monkeypatch.setattr("dreampad.app.open_folder", lambda path: calls.append((path,)))
    monkeypatch.setattr("dreampad.app.open_application_shortcut", lambda path, base: calls.append((path, base)))
    monkeypatch.setattr("dreampad.app.activate_running_application", lambda path, base: False)
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    window.list.setCurrentRow(1)
    button = Button("id", "Action", action_type=kind, folder_path=str(tmp_path), application_path=str(shortcut))
    assert window.update_buttons((button,))
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 tile-press-v1\n".encode())
    transfer = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer} 0\n".encode())
    press = f"DREAMPAD/1 TILE_PRESS {nonce} {transfer} 0\n".encode()
    port.receive(press)
    assert not calls
    window.enable_actions.setChecked(True)
    port.receive(press)
    assert calls == ([(str(tmp_path),)] if kind == "folder" else [(str(shortcut), tmp_path)])
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_actions_require_opt_in_without_warning_and_pause_on_disconnect(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from dreampad.app import MainWindow, display_page_key

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    sent = []
    monkeypatch.setattr("dreampad.app.send_shortcut", sent.append)
    window = MainWindow(tmp_path / "profiles.json")
    window.timer.stop()
    window.auto_send_profile.setChecked(False)
    window.list.setCurrentRow(1)
    window.update_buttons((Button("fit", "Fit", shortcut="Ctrl+F"),))
    probe = window.device_probe
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 tile-press-v1\n".encode())
    window.send_selected_page()
    transfer_id = probe.pending_transfer[0]
    while probe.pending_frames:
        probe.send_next_frame()
    port.receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer_id} 0\n".encode())
    press = f"DREAMPAD/1 TILE_PRESS {nonce} {transfer_id} 0\n".encode()
    port.receive(press)
    assert not sent
    assert not window.enable_actions.isChecked()

    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args: warnings.append(True) or QMessageBox.StandardButton.Yes)
    window.enable_actions.setChecked(True)
    assert window.enable_actions.isChecked()
    assert not warnings
    port.receive(press)
    assert sent == ["Ctrl+F"]

    profile = window.profiles[1]
    window.profiles[1] = replace(profile, buttons=(replace(profile.buttons[0], shortcut="Ctrl+G"),))
    port.receive(press)
    assert sent == ["Ctrl+F"]
    assert "changed" in window.button_event_status.text()
    window.profiles[1] = profile
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "other.exe")
    port.receive(press)
    assert sent == ["Ctrl+F"]
    assert "not active" in window.button_event_status.text()

    macros = []
    monkeypatch.setattr("dreampad.app.send_macro", macros.append)
    macro_button = replace(profile.buttons[0], action_type="macro", shortcut="V, F")
    macro_profile = replace(profile, buttons=(macro_button,))
    window.profiles[1] = macro_profile
    window._displayed_page = (transfer_id, display_page_key(macro_profile, 0), 1)
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    port.receive(press)
    assert macros == ["V, F"]

    script_button = replace(profile.buttons[0], action_type="script", script_path="test.py")
    script_profile = replace(profile, buttons=(script_button,))
    window.profiles[1] = script_profile
    window._displayed_page = (transfer_id, display_page_key(script_profile, 0), 1)
    monkeypatch.setattr("dreampad.app.script_command", lambda *_args: (["interpreter", "test.py"], tmp_path))
    launches = []

    class Process:
        def poll(self):
            return 7

    def launch(*args, **kwargs):
        launches.append((args, kwargs))
        return Process()

    monkeypatch.setattr("dreampad.app.subprocess.Popen", launch)
    port.receive(press)
    assert len(launches) == 1
    assert launches[0][1]["shell"] is False
    port.receive(press)
    assert len(launches) == 1
    assert "already running" in window.button_event_status.text()
    window.poll_script()
    assert "code 7" in window.button_event_status.text()
    probe.close()
    assert window.enable_actions.isChecked()
    assert not window.enable_actions.isEnabled()
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_action_preference_survives_restart_disconnect_and_reconnection(tmp_path, monkeypatch):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    ports = []

    def create_probe(parent):
        port = FakePort()
        ports.append(port)
        return DeviceProbe(parent, port)

    def connect(window):
        window.device_probe.open("COM3")
        nonce = window.device_probe.pending
        ports[-1].receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1 tile-press-v1\n".encode())

    def check_in_new_process(enabled):
        code = (
            "import sys; sys.path.insert(0, sys.argv[2]); "
            "from PySide6.QtWidgets import QApplication; from dreampad.app import MainWindow; "
            "from pathlib import Path; app = QApplication([]); window = MainWindow(Path(sys.argv[1])); "
            "assert window.enable_actions.isChecked() == (sys.argv[3] == 'true'); window.close()"
        )
        desktop = Path(__file__).resolve().parents[1] / "desktop"
        subprocess.run([sys.executable, "-c", code, str(path), str(desktop), str(enabled).lower()], check=True)

    monkeypatch.setattr("dreampad.app.DeviceProbe", create_probe)
    monkeypatch.setattr("dreampad.app.foreground_executable", lambda: "freecad.exe")
    sent = []
    monkeypatch.setattr("dreampad.app.send_shortcut", sent.append)
    window = MainWindow(path)
    assert not window.enable_actions.isChecked()
    window.list.setCurrentRow(1)
    window.update_buttons((Button("fit", "Fit", shortcut="Ctrl+F"),))
    window.theme_selector.setCurrentIndex(window.theme_selector.findData("dark"))
    connect(window)
    window.enable_actions.setChecked(True)
    window.close()
    app.processEvents()
    check_in_new_process(True)

    restored = MainWindow(path)
    assert restored.enable_actions.isChecked()
    assert not restored.enable_actions.isEnabled()
    assert restored.theme_selector.currentData() == "dark"
    restored.auto_send_profile.setChecked(False)
    restored.list.setCurrentRow(1)
    connect(restored)
    assert restored.enable_actions.isChecked()
    assert restored.enable_actions.isEnabled()
    restored.send_selected_page()
    nonce = restored.device_probe.session_nonce
    transfer_id = restored.device_probe.pending_transfer[0]
    while restored.device_probe.pending_frames:
        restored.device_probe.send_next_frame()
    ports[-1].receive(f"DREAMPAD/1 PAGE_OK {nonce} {transfer_id} 0\n".encode())
    ports[-1].receive(f"DREAMPAD/1 TILE_PRESS {nonce} {transfer_id} 0\n".encode())
    assert sent == ["Ctrl+F"]
    restored.disconnect_usb()
    assert restored.enable_actions.isChecked()
    assert not restored.enable_actions.isEnabled()
    connect(restored)
    assert restored.enable_actions.isChecked()
    assert restored.enable_actions.isEnabled()
    restored.enable_actions.setChecked(False)
    restored.close()
    app.processEvents()
    check_in_new_process(False)

    disabled = MainWindow(path)
    assert not disabled.enable_actions.isChecked()
    connect(disabled)
    assert not disabled.enable_actions.isChecked()
    disabled.close()
    app.processEvents()


def test_usb_automatic_reconnect_remembers_confirmed_device_and_follows_port_changes(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog
    from PySide6.QtSerialPort import QSerialPortInfo
    from dreampad.app import MainWindow, SerialPortDialog

    class PortInfo:
        def __init__(self, name, serial):
            self.name = name
            self.serial = serial

        def portName(self):
            return self.name

        def description(self):
            return ""

        def hasVendorIdentifier(self):
            return True

        def vendorIdentifier(self):
            return 0x303A

        def hasProductIdentifier(self):
            return True

        def productIdentifier(self):
            return 0x1001

        def serialNumber(self):
            return self.serial

    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    ports = [PortInfo("COM3", "device-a"), PortInfo("COM8", "other")]
    monkeypatch.setattr(QSerialPortInfo, "availablePorts", lambda: ports)
    created = []

    def create_probe(parent):
        port = FakePort()
        created.append(port)
        return DeviceProbe(parent, port)

    monkeypatch.setattr("dreampad.app.DeviceProbe", create_probe)
    window = MainWindow(path)
    assert not created[-1].isOpen()

    def select(dialog):
        dialog.port_name.setText("COM3")
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(SerialPortDialog, "exec", select)
    window.connect_usb()
    nonce = window.device_probe.pending
    created[-1].receive(f"DREAMPAD/1 PONG {nonce}\n".encode())
    window.close()
    app.processEvents()

    ports[:] = [PortInfo("COM8", "other"), PortInfo("COM5", "device-a")]
    restored = MainWindow(path)
    assert created[-1].isOpen()
    assert created[-1].name == "COM5"
    nonce = restored.device_probe.pending
    created[-1].receive(f"DREAMPAD/1 PONG {nonce}\n".encode())
    restored.device_probe.close()
    ports[:] = [PortInfo("COM6", "device-a")]
    restored.try_auto_connect_usb()
    assert created[-1].name == "COM6"
    restored.disconnect_usb()
    restored.try_auto_connect_usb()
    assert not created[-1].isOpen()
    restored.close()
    app.processEvents()


def test_usb_auto_reconnect_refuses_ambiguous_identity_and_unconfirmed_port(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog
    from PySide6.QtSerialPort import QSerialPortInfo
    from dreampad.app import MainWindow, SerialPortDialog

    class PortInfo:
        def __init__(self, name):
            self.name = name

        def portName(self):
            return self.name

        def description(self):
            return ""

        def hasVendorIdentifier(self):
            return True

        def vendorIdentifier(self):
            return 0x303A

        def hasProductIdentifier(self):
            return True

        def productIdentifier(self):
            return 0x1001

        def serialNumber(self):
            return "duplicate"

    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    ports = [PortInfo("COM3")]
    monkeypatch.setattr(QSerialPortInfo, "availablePorts", lambda: ports)
    created = []

    def create_probe(parent):
        port = FakePort()
        created.append(port)
        return DeviceProbe(parent, port)

    monkeypatch.setattr("dreampad.app.DeviceProbe", create_probe)
    window = MainWindow(path)
    monkeypatch.setattr(SerialPortDialog, "exec", lambda dialog: (
        dialog.port_name.setText("COM3") or QDialog.DialogCode.Accepted
    ))
    window.connect_usb()
    window.close()
    restored = MainWindow(path)
    assert not created[-1].isOpen()
    restored.connect_usb()
    nonce = restored.device_probe.pending
    created[-1].receive(f"DREAMPAD/1 PONG {nonce}\n".encode())
    restored.close()
    ports.append(PortInfo("COM4"))
    ambiguous = MainWindow(path)
    assert not created[-1].isOpen()
    assert "multiple" in ambiguous.status.text().lower()
    ambiguous.close()
    app.processEvents()


def test_usb_identity_save_failure_is_reported_and_auto_connect_stays_paused(tmp_path, monkeypatch):
    from PySide6.QtSerialPort import QSerialPortInfo
    from dreampad.app import MainWindow

    class PortInfo:
        def portName(self):
            return "COM3"

        def hasVendorIdentifier(self):
            return True

        def vendorIdentifier(self):
            return 0x303A

        def hasProductIdentifier(self):
            return True

        def productIdentifier(self):
            return 0x1001

        def serialNumber(self):
            return "device-a"

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QSerialPortInfo, "availablePorts", lambda: [PortInfo()])
    port = FakePort()
    monkeypatch.setattr("dreampad.app.DeviceProbe", lambda parent: DeviceProbe(parent, port))

    def fail_save(*_args):
        raise OSError("disk full")

    monkeypatch.setattr("dreampad.app.save_usb_identity", fail_save)
    window = MainWindow(tmp_path / "profiles.json")
    window.manual_usb_port = "COM3"
    window.auto_usb_paused = True
    window.device_probe.open("COM3")
    nonce = window.device_probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\n".encode())
    assert "disk full" in window.status.text()
    assert window.remembered_usb is None
    window.device_probe.close()
    window.try_auto_connect_usb()
    assert not port.isOpen()
    window.close()
    app.processEvents()


def test_invalid_saved_usb_identity_is_reported(tmp_path):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    (tmp_path / "settings.ini").write_text("[usb]\ndevice=invalid\n", encoding="utf-8")
    with pytest.raises(ValueError, match="USB"):
        MainWindow(tmp_path / "profiles.json")
    app.processEvents()


def test_action_preference_save_failure_reverts_selection(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    window = MainWindow(tmp_path / "profiles.json")
    errors = []

    def fail_save(*_args):
        raise OSError("disk full")

    monkeypatch.setattr("dreampad.app.save_actions_enabled", fail_save)
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[-1]))
    window.enable_actions.setChecked(True)
    assert not window.enable_actions.isChecked()
    assert errors == ["disk full"]
    window.close()
    app.processEvents()


@pytest.mark.usefixtures("connected_page_edits")
def test_import_disables_saved_actions_and_aborts_if_setting_cannot_be_saved(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from dreampad.app import MainWindow
    from dreampad.profiles import save

    app = QApplication.instance() or QApplication([])
    path = tmp_path / "profiles.json"
    window = MainWindow(path)
    window.enable_actions.setChecked(True)
    imported_path = tmp_path / "import.json"
    imported = [replace(window.profiles[0], name="Imported")]
    save(imported_path, imported)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args: (str(imported_path), ""))
    monkeypatch.setattr(QMessageBox, "question", lambda *_args: QMessageBox.StandardButton.Yes)
    errors = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *args: errors.append(args[-1]))

    with monkeypatch.context() as context:
        def fail_save(*_args):
            raise OSError("disk full")

        context.setattr("dreampad.app.save_actions_enabled", fail_save)
        window.import_profiles()
        assert window.enable_actions.isChecked()
        assert window.profiles != imported
        assert errors == ["disk full"]

    window.import_profiles()
    assert not window.enable_actions.isChecked()
    assert window.profiles == imported
    window.close()
    restored = MainWindow(path)
    assert not restored.enable_actions.isChecked()
    restored.close()
    app.processEvents()


def test_invalid_action_preference_is_reported(tmp_path):
    from dreampad.app import MainWindow

    app = QApplication.instance() or QApplication([])
    (tmp_path / "settings.ini").write_text("[actions]\nenabled=invalid\n", encoding="utf-8")
    with pytest.raises(ValueError, match="action"):
        MainWindow(tmp_path / "profiles.json")
    app.processEvents()


@pytest.mark.parametrize("cache", ["icon-cache-v1", "icon-cache-v2", "icon-cache-v1 icon-cache-v2"])
def test_probe_accepts_full_firmware_capabilities(cache):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.open("COM3")
    nonce = probe.pending
    capabilities = (
        "page-v1 grid-20-v1 page-nav-v1 page-flow-v1 tile-press-v1 icon-raw-v1 "
        "icon-bulk-v1 icon-fit-v1 clock-v1 theme-v1 home-v1 health-v1 "
        "profile-menu-v1 home-nav-v1 profile-grid-v1 icon-background-v1 "
        "tile-long-v1 tile-state-v1 footer-nav-v1 "
        f"{cache} icon-sd-v1"
    )
    response = f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} {capabilities}\n".encode()
    port.receive(response[:100])
    port.receive(response[100:])
    assert probe.connected
    assert probe.capabilities == frozenset(capabilities.split())
    probe.close()
    app.processEvents()


@pytest.mark.parametrize(("count", "valid"), [(64, True), (65, False)])
def test_probe_bounds_capability_count(count, valid):
    probe = DeviceProbe(port=FakePort())
    probe.awaiting_capabilities = "a" * 32
    values = [f"cap-{i}" for i in range(count)]
    probe.handle_line(("DREAMPAD/1 CAPS " + "a" * 32 + " " + " ".join(values)).encode())
    assert probe.capabilities == frozenset(values if valid else ())
    probe.close()


def test_invalid_capability_response_clears_previous_support():
    probe = DeviceProbe(port=FakePort())
    statuses = []
    probe.status_changed.connect(statuses.append)
    probe.capabilities = frozenset({"page-v1", "grid-20-v1"})
    probe.awaiting_capabilities = "a" * 32
    probe.handle_line(b"DREAMPAD/1 CAPS " + b"a" * 32 + b" invalid!")
    assert probe.capabilities == frozenset()
    assert statuses == ["Device: invalid capability response"]
    probe.close()


def test_page_send_timeout_and_disconnect_are_reported(monkeypatch):
    app = QApplication.instance() or QApplication([])
    clock = [10.0]
    monkeypatch.setattr("dreampad.device_probe.time.monotonic", lambda: clock[0])
    port = FakePort()
    probe = DeviceProbe(port=port)
    errors = []
    probe.page_send_error.connect(errors.append)
    probe.open("COM3")
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1\n".encode())
    probe.send_page(Page("CAD", (None,) * PAGE_SIZE), 0, 1, ())
    while probe.pending_frames:
        probe.send_next_frame()
    clock[0] += 10
    probe.poll()
    assert "timed out" in errors[-1]
    nonce = probe.pending
    port.receive(f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} page-v1 grid-20-v1\n".encode())
    probe.send_page(Page("CAD", (None,) * PAGE_SIZE), 0, 1, ())
    probe.close()
    assert "closed" in errors[-1]
    app.processEvents()
