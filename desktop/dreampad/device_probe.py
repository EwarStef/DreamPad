"""Explicit USB serial connectivity check; it does not authenticate a device."""

from __future__ import annotations

import hashlib
import logging
import re
import sys
import time
import zlib
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QIODevice, QObject, QRectF, QSize, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtSerialPort import QSerialPort

from .preview import draw_icon_label, load_png_image
from .computer_health import HealthSample
from .diagnostic_dump_session import DiagnosticDumpSession
from .profiles import HOME_SIZE, LABELLED_ICONS, PAGE_SIZE, Button, Page

_logger = logging.getLogger(__name__)

GRID_ICON_SIZE = QSize(98, 80)
HOME_ICON_SIZE = QSize(204, 74)
ICON_CHUNK_BYTES = 64
ICON_BLOB_BYTES = 1024
FOOTER_ICON_SIZE = QSize(24, 24)
FOOTER_ICON_BYTES = FOOTER_ICON_SIZE.width() * FOOTER_ICON_SIZE.height() * 2
FIRMWARE_TIMING_MARKERS = (
    b"Page render:",
    b"Page invalidations:",
    b"NAV_TIMING ",
    b"NAV_SOURCE_TIMING ",
    b"NAV_TIMING_BUFFER ",
    b"NAV_TIMING_DUMP_DONE ",
    b"TOUCH_LATENCY ",
    b"TOUCH_LATENCY_BUFFER ",
    b"TOUCH_LATENCY_DUMP_DONE ",
    b"TOUCH_READ_TRACE ",
    b"TOUCH_IRQ ",
    b"TOUCH_IRQ_BUFFER ",
    b"MEMORY_STATUS ",
    b"MEMORY_STATUS_BUFFER ",
    b"task_wdt:",
    b"PAGE_DIAG ",
    b"PAGE_FRAME_DMA_COMPLETE ",
    b"PREFETCH_DIAG ",
)


@dataclass(frozen=True)
class DeviceMetrics:
    uptime_seconds: int
    internal_free: int
    internal_total: int
    psram_free: int
    psram_total: int


@dataclass(frozen=True)
class DeviceInfo:
    firmware_version: str
    temperature_tenths: int | None


@dataclass(frozen=True)
class FooterButton:
    label: str = "Set target"
    icon: str = ""
    enabled: bool = False


def encode_footer_frames(
    nonce: str, transfer_id: str, buttons: tuple[FooterButton, FooterButton],
    *, icon_base: Path | None = None,
) -> list[bytes]:
    if not re.fullmatch(r"[0-9a-f]{32}", nonce) or not re.fullmatch(r"[0-9a-f]{32}", transfer_id):
        raise ValueError("Invalid footer navigation transfer token.")
    frames = [f"DREAMPAD/1 FOOTER_BEGIN {nonce} {transfer_id} 0\n"]
    sequence = 1
    for slot, button in enumerate(buttons):
        label = button.label.encode("utf-8")
        if (len(label) > 64 or (button.enabled and not label)
                or any(byte < 32 or byte == 127 for byte in label)):
            raise ValueError("Footer navigation labels must be at most 64 UTF-8 bytes without control characters.")
        pixels = b""
        if button.icon:
            image, error = load_png_image(button.icon, icon_base or Path.cwd(), FOOTER_ICON_SIZE)
            if error:
                raise ValueError(f"Footer button {slot + 1} icon: {error}")
            if sys.byteorder != "little":
                raise ValueError("Footer icon transfer requires a little-endian host.")
            canvas = QImage(FOOTER_ICON_SIZE, QImage.Format.Format_RGB16)
            if canvas.isNull():
                raise ValueError("Cannot allocate the footer button icon image.")
            canvas.fill(QColor("#354976"))
            painter = QPainter(canvas)
            if not painter.isActive():
                raise ValueError("Cannot render the footer button icon image.")
            painter.drawImage(0, 0, image)
            painter.end()
            pixels = canvas.constBits().tobytes()
            if len(pixels) != FOOTER_ICON_BYTES:
                raise ValueError("Footer icon rendering returned an unexpected pixel count.")
        crc = zlib.crc32(pixels) if pixels else 0
        frames.append(
            f"DREAMPAD/1 FOOTER_BUTTON {nonce} {transfer_id} {sequence} {slot} "
            f"{int(button.enabled)} {int(bool(pixels))} {crc:08X} {label.hex()}\n"
        )
        sequence += 1
        for offset in range(0, len(pixels), ICON_CHUNK_BYTES):
            chunk = pixels[offset:offset + ICON_CHUNK_BYTES]
            frames.append(
                f"DREAMPAD/1 FOOTER_ICON {nonce} {transfer_id} {sequence} {slot} "
                f"{offset} {chunk.hex()}\n"
            )
            sequence += 1
    frames.append(f"DREAMPAD/1 FOOTER_COMMIT {nonce} {transfer_id} {sequence}\n")
    encoded = [frame.encode("ascii") for frame in frames]
    if any(len(frame) >= 256 for frame in encoded):
        raise ValueError("Footer navigation frame exceeds the USB protocol limit.")
    return encoded


def page_needs_icons(page: Page, buttons: tuple[Button, ...]) -> bool:
    by_id = {button.id: button for button in buttons}
    return any(
        identifier in by_id and (
            not by_id[identifier].name.strip()
            or by_id[identifier].icon in LABELLED_ICONS
        )
        for identifier in page.slots if identifier is not None
    )


def encode_page_frames(
    nonce: str, transfer_id: str, page_index: int, page_count: int,
    page: Page, buttons: tuple[Button, ...], *, icon_base: Path | None = None,
    fast_icons: bool = False, cache_icons: bool = False, fast_reference: bool = False,
    clock_supported: bool = False, home: bool = False, icon_background: str | None = None,
) -> list[bytes]:
    if cache_icons and not fast_icons:
        raise ValueError("Icon caching requires the bulk icon protocol.")
    if fast_reference and not cache_icons:
        raise ValueError("Fast icon references require icon caching.")
    if not re.fullmatch(r"[0-9a-f]{32}", nonce) or not re.fullmatch(r"[0-9a-f]{32}", transfer_id):
        raise ValueError("Invalid USB transfer token.")
    if not 0 <= page_index < page_count <= 10000 or len(page.slots) != PAGE_SIZE:
        raise ValueError("Invalid profile page index or slot count.")
    if home and any(page.slots[HOME_SIZE:]):
        raise ValueError("Home must have at most ten positions.")
    if page.kind == "health" and (home or any(page.slots)):
        raise ValueError("Computer health must be empty.")
    if (
        len(page.name.encode("utf-8")) > 64 or not page.name.strip()
        or any(ord(char) < 32 or ord(char) == 127 for char in page.name)
    ):
        raise ValueError("Page name must contain 1 to 64 UTF-8 bytes without control characters.")
    by_id = {button.id: button for button in buttons}
    frames: list[str | bytes] = [
        f"DREAMPAD/1 PAGE_BEGIN {nonce} {transfer_id} {page_index} {page_count} {page.name.encode('utf-8').hex()}"
        f"{' H' if home else ' M' if page.kind == 'health' else ' G'}\n"
    ]
    rendered: dict[tuple[str, str, str], bytes] = {}
    icon_size = HOME_ICON_SIZE if home else GRID_ICON_SIZE
    for slot, identifier in enumerate(page.slots):
        if identifier is None:
            continue
        button = by_id.get(identifier)
        if button is None:
            raise ValueError("Profile page refers to a missing button.")
        name = button.name.encode("utf-8") if button.name.strip() else b""
        labelled_icon = button.icon in LABELLED_ICONS
        if (not labelled_icon and len(name) > 64) or any(byte < 32 or byte == 127 for byte in name):
            raise ValueError("Button name must contain 1 to 64 UTF-8 bytes without control characters.")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", button.color):
            raise ValueError("Button color must be a hexadecimal color.")
        if button.action_type == "clock":
            if not clock_supported:
                raise ValueError("Connected firmware does not support the clock widget; update the firmware.")
            frames.append(f"DREAMPAD/1 TILE {nonce} {transfer_id} {slot} {button.color[1:].upper()} C\n")
        elif name and not labelled_icon:
            frames.append(
                f"DREAMPAD/1 TILE {nonce} {transfer_id} {slot} {button.color[1:].upper()} {name.hex()}\n"
            )
        else:
            if not button.icon.strip():
                raise ValueError("Button needs a name or a PNG icon.")
            background = icon_background if icon_background is not None else button.color
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", background):
                raise ValueError("Icon background must be a hexadecimal color.")
            key = (button.icon.strip(), background.lower(), button.name.strip() if labelled_icon else "")
            if key not in rendered:
                image, error = load_png_image(key[0], icon_base or Path.cwd(), icon_size)
                if error:
                    raise ValueError(f"Icon for position {slot + 1}: {error}")
                if sys.byteorder != "little":
                    raise ValueError("Icon transfer requires a little-endian host.")
                canvas = QImage(icon_size, QImage.Format.Format_RGB16)
                if canvas.isNull():
                    raise ValueError("Cannot allocate the device icon image.")
                canvas.fill(QColor(background))
                painter = QPainter(canvas)
                if not painter.isActive():
                    raise ValueError("Cannot render the device icon image.")
                x = (icon_size.width() - image.width()) // 2
                y = (icon_size.height() - image.height()) // 2
                painter.drawImage(x, y, image)
                if labelled_icon:
                    draw_icon_label(painter, key[0], QRectF(x, y, image.width(), image.height()), button.name.strip())
                painter.end()
                rendered[key] = canvas.constBits().tobytes()
            pixels = rendered[key]
            crc = zlib.crc32(pixels)
            digest = hashlib.sha256(pixels).hexdigest() if cache_icons else ""
            if fast_reference:
                frames.append(
                    f"DREAMPAD/1 ICON_TILE {nonce} {transfer_id} {slot} "
                    f"{background[1:].upper()} {crc:08X} {digest}\n"
                )
            else:
                frames.append(
                    f"DREAMPAD/1 TILE {nonce} {transfer_id} {slot} {background[1:].upper()} I{crc:08X}\n"
                )
                if cache_icons:
                    frames.append(f"DREAMPAD/1 ICON_REF {nonce} {transfer_id} {slot} {digest}\n")
            if fast_icons:
                for offset in range(0, len(pixels), ICON_BLOB_BYTES):
                    chunk = pixels[offset:offset + ICON_BLOB_BYTES]
                    header = f"DREAMPAD/1 ICON_BLOB {nonce} {transfer_id} {slot} {offset} {len(chunk)}\n"
                    frames.append(header.encode("ascii") + chunk)
            else:
                for offset in range(0, len(pixels), ICON_CHUNK_BYTES):
                    chunk = pixels[offset:offset + ICON_CHUNK_BYTES].hex()
                    frames.append(f"DREAMPAD/1 ICON_DATA {nonce} {transfer_id} {slot} {offset} {chunk}\n")
    frames.append(f"DREAMPAD/1 PAGE_COMMIT {nonce} {transfer_id}\n")
    encoded = [frame.encode("ascii") if isinstance(frame, str) else frame for frame in frames]
    if any(len(frame.split(b"\n", 1)[0]) >= 256 for frame in encoded):
        raise ValueError("Profile page frame exceeds the USB protocol limit.")
    return encoded


def page_cache_key(frames: list[bytes] | deque[bytes]) -> str:
    digest = hashlib.sha256()
    for frame in frames:
        header, separator, payload = frame.partition(b"\n")
        fields = header.split(b" ")
        if len(fields) < 4 or fields[0] != b"DREAMPAD/1" or not separator:
            raise ValueError("Invalid page frame.")
        fields[2:4] = [b"", b""]
        canonical = b" ".join(fields) + separator + payload
        digest.update(len(canonical).to_bytes(4, "big"))
        digest.update(canonical)
    return digest.hexdigest()


def parse_info(values: list[bytes]) -> DeviceInfo | None:
    if len(values) != 2 or not re.fullmatch(rb"[A-Za-z0-9._+-]{1,31}", values[0]):
        return None
    raw_temperature = values[1]
    temperature = None
    if raw_temperature != b"-":
        if not re.fullmatch(rb"-?[0-9]{1,3}", raw_temperature):
            return None
        temperature = int(raw_temperature)
        if not -100 <= temperature <= 800:
            return None
    return DeviceInfo(values[0].decode("ascii"), temperature)


def parse_metrics(values: list[bytes]) -> DeviceMetrics | None:
    if len(values) != 5 or any(not value.isdigit() or len(value) > 20 for value in values):
        return None
    uptime, internal_free, internal_total, psram_free, psram_total = (int(value) for value in values)
    if (
        uptime > (1 << 64) - 1
        or any(value > (1 << 32) - 1 for value in (internal_free, internal_total, psram_free, psram_total))
        or internal_free > internal_total or psram_free > psram_total
    ):
        return None
    return DeviceMetrics(uptime, internal_free, internal_total, psram_free, psram_total)


class DeviceProbe(QObject):
    status_changed = Signal(str)
    connection_established = Signal(str)
    metrics_changed = Signal(object)
    metrics_error = Signal(str)
    info_changed = Signal(object)
    info_error = Signal(str)
    capabilities_changed = Signal(object)
    page_sent = Signal(str)
    page_send_error = Signal(str)
    page_requested = Signal(str, int)
    footer_requested = Signal(str, int)
    page_list_requested = Signal(str, int)
    page_selected = Signal(str, str, int)
    page_menu_closed = Signal(str)
    profile_list_requested = Signal(str, int)
    profile_requested = Signal(str, str, int)
    home_requested = Signal(str)
    tile_pressed = Signal(str, int)
    tile_long_pressed = Signal(str, int)
    volume_requested = Signal(str, int)
    volume_mute_requested = Signal(str, bool)
    volume_sync_requested = Signal()
    display_brightness_changed = Signal(int)
    display_brightness_error = Signal(str)
    page_display_error = Signal(str)
    header_clock_size_error = Signal(str)
    firmware_timing_line = Signal(str)
    firmware_dump_status = Signal(str, str)

    def __init__(self, parent: QObject | None = None, port: QSerialPort | None = None) -> None:
        super().__init__(parent)
        self.serial_port = port if port is not None else QSerialPort(self)
        self.port: QSerialPort = self.serial_port
        self.port.readyRead.connect(self.read)
        self.port.errorOccurred.connect(self.on_error)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.buffer = bytearray()
        self.discard_line = False
        self.pending: str | None = None
        self.sent_at = 0.0
        self.connected = False
        self.awaiting_metrics: str | None = None
        self.metrics: DeviceMetrics | None = None
        self.metrics_at = 0.0
        self.invalid_metrics = False
        self.awaiting_info: str | None = None
        self.info: DeviceInfo | None = None
        self.info_at = 0.0
        self.invalid_info = False
        self.awaiting_capabilities: str | None = None
        self.session_nonce: str | None = None
        self.capabilities: frozenset[str] = frozenset()
        self.capabilities_at = 0.0
        self.pending_frames: deque[bytes] = deque()
        self.pending_transfer: tuple[str, int] | None = None
        self.pending_footer_transfer: str | None = None
        self.pending_footer_frames: deque[bytes] = deque()
        self.pending_footer_sequence: int | None = None
        self.footer_transfer_deadline = 0.0
        self.footer_buttons: tuple[FooterButton, FooterButton] = (FooterButton(), FooterButton())
        self.pending_footer_buttons: tuple[FooterButton, FooterButton] | None = None
        self.synced_footer: tuple[str, tuple[FooterButton, FooterButton]] | None = None
        self.footer_cache_token: tuple[str, tuple[FooterButton, FooterButton]] | None = None
        self.awaiting_footer_state: tuple[str, float] | None = None
        self.deferred_page: tuple[Page, int, tuple[Button, ...], bool] | None = None
        self.flow_control = False
        self.expected_frame_ack: int | None = None
        self.expected_icon_reference = False
        self.pending_page_cache = False
        self.page_transfer_started_ns: int | None = None
        self.page_cache_query_started_ns: int | None = None
        self.page_cache_result = "bypass"
        self.pending_display_brightness: tuple[str, int, float] | None = None
        self.next_frame_sequence = 0
        self.transfer_deadline = 0.0
        self.icon_base = Path.cwd()
        self.fast_icons = False
        self.cache_icons = False
        self.clock_synced_nonce: str | None = None
        self.date_synced_nonce: str | None = None
        self.device_theme = "dark"
        self.synced_theme: tuple[str, str] | None = None
        self.page_display = "both"
        self.synced_page_display: tuple[str, str] | None = None
        self.pending_page_display: tuple[str, str, float] | None = None
        self.header_clock_size = "100"
        self.synced_header_clock_size: tuple[str, str] | None = None
        self.pending_header_clock_size: tuple[str, str, float] | None = None
        self.long_press_subscribed = False
        self.transfer_timer = QTimer(self)
        self.transfer_timer.setInterval(100)
        self.transfer_timer.timeout.connect(self.send_next_frame)
        self.diagnostic_dump: DiagnosticDumpSession | None = None
        self.diagnostic_dump_pending: bytes | None = None
        self.diagnostic_dump_emitted = 0
        self.diagnostic_dump_reported = False
        self.diagnostic_dump_timer = QTimer(self)
        self.diagnostic_dump_timer.setInterval(100)
        self.diagnostic_dump_timer.timeout.connect(self._diagnostic_dump_tick)

    def open(self, name: str) -> None:
        self.close()
        self.serial_port.setPortName(name)
        self.serial_port.setBaudRate(115200)
        if not self.serial_port.open(QIODevice.OpenModeFlag.ReadWrite):
            self.status_changed.emit(f"Device: cannot open {name}: {self.serial_port.errorString()}")
            return
        self.status_changed.emit(f"Device: checking {name}...")
        self.timer.start(1000)
        self.poll()

    def transport_name(self) -> str:
        return "USB"

    def request_firmware_timing_dump(self) -> bool:
        if not self.port.isOpen() or not self.connected:
            self.status_changed.emit("Device: connect before requesting firmware timing data.")
            return False
        if self.diagnostic_dump is not None and self.diagnostic_dump.status == "receiving":
            self.status_changed.emit("Device: firmware timing dump is already in progress.")
            return False
        if "diagnostic-dump-v2" in self.capabilities:
            self.diagnostic_dump = DiagnosticDumpSession(uuid4().hex)
            self.diagnostic_dump_emitted = 0
            self.diagnostic_dump_reported = False
            self.diagnostic_dump_pending = self.diagnostic_dump.start(time.monotonic())
            self.firmware_dump_status.emit("receiving", "")
            if self.diagnostic_dump.status != "receiving":
                return False
            self.diagnostic_dump_timer.start()
            return self._send_diagnostic_dump_pending()
        command = b"DREAMPAD/1 TOUCH_LATENCY_DUMP\n"
        if self.port.write(command) != len(command):
            self.status_changed.emit(
                f"Device: cannot request firmware timing data: {self.port.errorString()}"
            )
            return False
        return True

    def _send_diagnostic_dump_pending(self) -> bool:
        session = self.diagnostic_dump
        if session is None or session.status != "receiving" or self.diagnostic_dump_pending is None:
            return True
        if self.pending_transfer is not None or self.pending_footer_transfer is not None:
            return True
        command = self.diagnostic_dump_pending
        written = self.port.write(command) if self.port.isOpen() else -1
        if session.status != "receiving":
            return False
        if written != len(command):
            session.fail(f"Diagnostic dump write failed: {self.port.errorString()}")
            self._finish_diagnostic_dump()
            self.close()
            self.status_changed.emit("Device: diagnostic dump write failed; disconnected")
            return False
        self.diagnostic_dump_pending = None
        session.sent(time.monotonic())
        return True

    def _finish_diagnostic_dump(self) -> None:
        session = self.diagnostic_dump
        if (session is None or session.status not in ("complete", "incomplete")
                or self.diagnostic_dump_reported):
            return
        self.diagnostic_dump_reported = True
        self.diagnostic_dump_timer.stop()
        self.diagnostic_dump_pending = None
        if session.status == "incomplete" and session.partial_record:
            self.firmware_timing_line.emit(
                f"FIRMWARE_DUMP_PARTIAL record={len(session.records)} "
                f"payload_hex={session.partial_record.hex()}"
            )
        self.firmware_dump_status.emit(session.status, session.error)

    def _diagnostic_dump_tick(self) -> None:
        session = self.diagnostic_dump
        if session is None or session.status != "receiving":
            return
        if self.pending_transfer is not None or self.pending_footer_transfer is not None:
            return
        if self.diagnostic_dump_pending is None:
            self.diagnostic_dump_pending = session.tick(time.monotonic())
        if session.status == "incomplete":
            self._finish_diagnostic_dump()
        else:
            self._send_diagnostic_dump_pending()

    def _handle_diagnostic_dump_line(self, line: bytes) -> None:
        session = self.diagnostic_dump
        if session is None or session.status != "receiving":
            return
        command = session.accept(line, time.monotonic())
        while self.diagnostic_dump_emitted < len(session.records):
            record = session.records[self.diagnostic_dump_emitted]
            try:
                text = record.decode("utf-8")
            except UnicodeDecodeError:
                text = ""
            if not text or "\n" in text or "\r" in text:
                self.firmware_timing_line.emit(
                    f"FIRMWARE_DUMP_INVALID record={self.diagnostic_dump_emitted} payload_hex={record.hex()}"
                )
                session.fail("Diagnostic dump contains an invalid text record")
                break
            self.diagnostic_dump_emitted += 1
            self.firmware_timing_line.emit(text)
        if session.status in ("complete", "incomplete"):
            self._finish_diagnostic_dump()
        elif command is not None:
            self.diagnostic_dump_pending = command
            self._send_diagnostic_dump_pending()

    def close(self) -> None:
        if self.diagnostic_dump is not None and self.diagnostic_dump.status == "receiving":
            self.diagnostic_dump.disconnect()
            self._finish_diagnostic_dump()
        self.timer.stop()
        if self.pending_transfer is not None:
            self.page_send_error.emit(f"{self.transport_name()} connection closed before the page transfer was acknowledged.")
        if self.pending_footer_transfer is not None:
            self.page_send_error.emit(
                f"{self.transport_name()} connection closed before footer navigation was acknowledged."
            )
        self.pending_transfer = None
        self.pending_footer_transfer = None
        self.pending_footer_frames.clear()
        self.pending_footer_sequence = None
        self.footer_transfer_deadline = 0.0
        self.pending_footer_buttons = None
        self.synced_footer = None
        self.footer_cache_token = None
        self.awaiting_footer_state = None
        self.pending_frames.clear()
        self.deferred_page = None
        self.flow_control = False
        self.expected_frame_ack = None
        self.expected_icon_reference = False
        self.pending_page_cache = False
        self.page_transfer_started_ns = None
        self.page_cache_query_started_ns = None
        self.page_cache_result = "bypass"
        self.pending_display_brightness = None
        self.transfer_timer.stop()
        if self.port.isOpen():
            self.port.close()
        self.buffer.clear()
        self.discard_line = False
        self.pending = None
        self.connected = False
        self.awaiting_metrics = None
        self.awaiting_info = None
        self.awaiting_capabilities = None
        self.session_nonce = None
        self.long_press_subscribed = False
        self.clock_synced_nonce = None
        self.date_synced_nonce = None
        self.synced_theme = None
        self.synced_page_display = None
        self.pending_page_display = None
        self.synced_header_clock_size = None
        self.pending_header_clock_size = None
        if self.capabilities:
            self.capabilities = frozenset()
            self.capabilities_changed.emit(self.capabilities)
        if self.metrics is not None or self.invalid_metrics:
            self.metrics = None
            self.invalid_metrics = False
            self.metrics_changed.emit(None)
        if self.info is not None or self.invalid_info:
            self.info = None
            self.invalid_info = False
            self.info_changed.emit(None)

    def poll(self) -> None:
        if not self.port.isOpen():
            return
        now = time.monotonic()
        if self.awaiting_footer_state is not None and "footer-state-v1" in self.capabilities:
            nonce, deadline = self.awaiting_footer_state
            if now >= deadline:
                self.awaiting_footer_state = None
                if nonce == self.session_nonce:
                    self.synced_footer = None
                    self.status_changed.emit("Device: footer state was not acknowledged; resending navigation")
                    self.sync_footer_navigation()
        if self.pending_page_display is not None:
            if now >= self.pending_page_display[2]:
                self.pending_page_display = None
                self.page_display_error.emit("Device page display was not acknowledged.")
            else:
                return
        if self.pending_header_clock_size is not None:
            if now >= self.pending_header_clock_size[2]:
                self.pending_header_clock_size = None
                self.header_clock_size_error.emit("Header clock size was not acknowledged.")
            else:
                return
        if self.pending_display_brightness is not None:
            if now >= self.pending_display_brightness[2]:
                self.pending_display_brightness = None
                self.display_brightness_error.emit("Display brightness was not acknowledged.")
            else:
                return
        if self.metrics is not None and now - self.metrics_at >= 3:
            self.metrics = None
            self.metrics_changed.emit(None)
        if self.info is not None and now - self.info_at >= 3:
            self.info = None
            self.info_changed.emit(None)
        if (self.capabilities and self.pending_transfer is None and self.pending_footer_transfer is None
                and now - self.capabilities_at >= 3):
            self.capabilities = frozenset()
            self.capabilities_changed.emit(self.capabilities)
        if (self.pending_transfer is not None and now >= self.transfer_deadline
                and not (self.deferred_page is not None and self.pending_footer_transfer is not None)):
            self.pending_transfer = None
            self.pending_frames.clear()
            self.deferred_page = None
            self.flow_control = False
            self.expected_frame_ack = None
            self.expected_icon_reference = False
            self.pending_page_cache = False
            self.transfer_timer.stop()
            self.page_send_error.emit("Page transfer timed out; device did not acknowledge it.")
        if self.pending_footer_transfer is not None and now >= self.footer_transfer_deadline:
            self.pending_footer_transfer = None
            self.pending_footer_frames.clear()
            self.pending_footer_sequence = None
            self.pending_footer_buttons = None
            self.page_send_error.emit("Footer navigation transfer timed out; device did not acknowledge it.")
            if self.deferred_page is not None:
                self.deferred_page = None
                self.pending_transfer = None
        if self.pending is not None:
            if now - self.sent_at >= 3:
                self.close()
                self.status_changed.emit(f"Device: no {self.transport_name()} probe response; disconnected")
            return
        if self.pending_transfer is not None or self.pending_footer_transfer is not None:
            return
        if self.awaiting_footer_state is not None and "footer-state-v1" in self.capabilities:
            return
        self.pending = uuid4().hex
        self.sent_at = now
        request = f"DREAMPAD/1 PING {self.pending}\n".encode("ascii")
        if self.port.write(request) != len(request):
            error = self.port.errorString()
            self.close()
            self.status_changed.emit(f"Device: {self.transport_name()} write failed: {error}")

    def read(self) -> None:
        for byte in bytes(self.port.readAll()):
            if byte == 10:
                if not self.discard_line:
                    self.handle_line(bytes(self.buffer).rstrip(b"\r"))
                self.buffer.clear()
                self.discard_line = False
            elif not self.discard_line:
                if len(self.buffer) >= 1024:
                    self.buffer.clear()
                    self.discard_line = True
                    message = "FIRMWARE_TIMING_OVERFLOW: serial line exceeded 1024 bytes and was discarded"
                    _logger.warning(message)
                    self.firmware_timing_line.emit(message)
                else:
                    self.buffer.append(byte)

    def handle_line(self, line: bytes) -> None:
        if line.startswith((b"DREAMPAD/1 DUMP_META ", b"DREAMPAD/1 DUMP_PART ",
                            b"DREAMPAD/1 DUMP_END ", b"DREAMPAD/1 DUMP_ERROR ")):
            self._handle_diagnostic_dump_line(line)
            return
        if any(marker in line for marker in FIRMWARE_TIMING_MARKERS):
            self.firmware_timing_line.emit(line.decode("utf-8", errors="replace"))
            return
        if self.pending is not None and line == f"DREAMPAD/1 PONG {self.pending}".encode("ascii"):
            self.awaiting_metrics = self.pending
            self.awaiting_info = self.pending
            self.awaiting_capabilities = self.pending
            self.awaiting_footer_state = (self.pending, time.monotonic() + 3)
            self.session_nonce = self.pending
            self.pending = None
            if not self.connected:
                self.connected = True
                self.status_changed.emit(f"Device: {self.transport_name()} probe responding on {self.port.portName()}")
                self.connection_established.emit(self.port.portName())
            self.sync_clock()
            self.sync_theme()
            self.sync_page_display()
            self.sync_header_clock_size()
            self.sync_date()
            if "home-v1" in self.capabilities:
                self.volume_sync_requested.emit()
            return
        parts = line.split(b" ")
        if (
            self.awaiting_footer_state is not None and self.session_nonce is not None
            and "footer-state-v1" in self.capabilities
            and len(parts) == 4 and parts[:2] == [b"DREAMPAD/1", b"FOOTER_STATE"]
            and parts[2] == self.awaiting_footer_state[0].encode("ascii")
            and parts[2] == self.session_nonce.encode("ascii")
        ):
            self.awaiting_footer_state = None
            if parts[3] != b"-" and not re.fullmatch(rb"[0-9a-f]{32}", parts[3]):
                self.status_changed.emit("Device: invalid footer state; resending navigation")
                self.synced_footer = None
            elif self.footer_cache_token == (parts[3].decode("ascii"), self.footer_buttons):
                self.synced_footer = (self.session_nonce, self.footer_buttons)
            else:
                self.synced_footer = None
            self.sync_footer_navigation()
            return
        if (
            self.pending_footer_transfer is not None and self.session_nonce is not None
            and len(parts) == 4 and parts[:2] == [b"DREAMPAD/1", b"FOOTER_ERROR"]
            and parts[2] == self.session_nonce.encode("ascii")
            and parts[3] == self.pending_footer_transfer.encode("ascii")
        ):
            self.pending_footer_transfer = None
            self.pending_footer_frames.clear()
            self.pending_footer_sequence = None
            self.pending_footer_buttons = None
            self.page_send_error.emit("Device rejected the footer navigation configuration.")
            if self.deferred_page is not None:
                self.deferred_page = None
                self.pending_transfer = None
            return
        if (
            self.pending_footer_transfer is not None and self.session_nonce is not None
            and len(parts) == 5 and parts[:2] == [b"DREAMPAD/1", b"FOOTER_NEXT"]
            and parts[2] == self.session_nonce.encode("ascii")
            and parts[3] == self.pending_footer_transfer.encode("ascii")
            and re.fullmatch(rb"[0-9]{1,5}", parts[4])
            and self.pending_footer_sequence == int(parts[4])
        ):
            self.pending_footer_sequence = None
            self.footer_transfer_deadline = time.monotonic() + 10
            self.send_next_footer_frame()
            return
        if (
            self.pending_footer_transfer is not None and self.session_nonce is not None
            and len(parts) == 4 and parts[:2] == [b"DREAMPAD/1", b"FOOTER_OK"]
            and parts[2] == self.session_nonce.encode("ascii")
            and parts[3] == self.pending_footer_transfer.encode("ascii")
            and not self.pending_footer_frames and self.pending_footer_sequence is None
        ):
            self.pending_footer_transfer = None
            self.footer_transfer_deadline = 0
            self.capabilities_at = time.monotonic()
            if self.pending_footer_buttons is not None:
                self.synced_footer = (self.session_nonce, self.pending_footer_buttons)
                self.footer_cache_token = (parts[3].decode("ascii"), self.pending_footer_buttons)
            self.pending_footer_buttons = None
            if self.deferred_page is not None:
                self.start_deferred_page()
            elif self.synced_footer != (self.session_nonce, self.footer_buttons):
                self.sync_footer_navigation()
            self.sync_header_clock_size()
            return
        if (
            self.port.isOpen() and self.connected and "footer-nav-v1" in self.capabilities
            and self.session_nonce is not None and len(parts) == 5
            and parts[:2] == [b"DREAMPAD/1", b"FOOTER_PRESS"]
            and parts[2] == self.session_nonce.encode("ascii")
            and re.fullmatch(rb"[0-9a-f]{32}", parts[3])
            and re.fullmatch(rb"[01]", parts[4])
        ):
            self.footer_requested.emit(parts[3].decode("ascii"), int(parts[4]))
            return
        if (
            self.pending_page_display is not None and len(parts) == 4
            and parts[:2] == [b"DREAMPAD/1", b"PAGE_DISPLAY_STATE"]
            and parts[2] == self.pending_page_display[0].encode("ascii")
            and parts[3] == self.pending_page_display[1].encode("ascii")
        ):
            self.synced_page_display = self.pending_page_display[:2]
            self.pending_page_display = None
            self.sync_page_display()
            self.sync_header_clock_size()
            return
        if (
            self.pending_header_clock_size is not None and len(parts) == 4
            and parts[:2] == [b"DREAMPAD/1", b"HEADER_CLOCK_SIZE_STATE"]
            and parts[2] == (self.session_nonce or "").encode("ascii")
            and parts[2] == self.pending_header_clock_size[0].encode("ascii")
            and parts[3] == self.pending_header_clock_size[1].encode("ascii")
        ):
            self.synced_header_clock_size = self.pending_header_clock_size[:2]
            self.pending_header_clock_size = None
            self.sync_header_clock_size()
            self.sync_page_display()
            self.sync_footer_navigation()
            return
        if (
            len(parts) == 4 and parts[:2] == [b"DREAMPAD/1", b"DISPLAY_BRIGHTNESS_STATE"]
            and parts[2] == (self.session_nonce or "").encode("ascii")
            and re.fullmatch(rb"[0-9]{1,3}", parts[3])
            and 20 <= int(parts[3]) <= 100
        ):
            brightness = int(parts[3])
            if self.pending_display_brightness is not None:
                nonce, expected, _ = self.pending_display_brightness
                if parts[2] == nonce.encode("ascii") and brightness == expected:
                    self.pending_display_brightness = None
            self.display_brightness_changed.emit(brightness)
            return
        if (
            self.pending_page_cache and self.pending_transfer is not None
            and len(parts) == 4 and parts[:2] in (
                [b"DREAMPAD/1", b"PAGE_HIT"], [b"DREAMPAD/1", b"PAGE_MISS"]
            )
            and parts[2] == (self.session_nonce or "").encode("ascii")
            and parts[3] == self.pending_transfer[0].encode("ascii")
        ):
            self.pending_page_cache = False
            self.transfer_deadline = time.monotonic() + 10
            self.page_cache_result = "hit" if parts[1] == b"PAGE_HIT" else "miss"
            if self.page_cache_query_started_ns is not None:
                query_us = (time.perf_counter_ns() - self.page_cache_query_started_ns) // 1000
                _logger.info(
                    "DREAMPAD_PERF event=page_cache result=%s query_roundtrip_us=%d",
                    self.page_cache_result, query_us,
                )
            self.page_cache_query_started_ns = None
            if parts[1] == b"PAGE_HIT":
                self.pending_frames.clear()
            else:
                self.send_next_frame()
            return
        if (
            self.flow_control and self.pending_transfer is not None and self.expected_frame_ack is not None
            and len(parts) == (6 if self.expected_icon_reference else 5)
            and parts[:2] == [b"DREAMPAD/1", b"PAGE_NEXT"]
            and parts[2] == (self.session_nonce or "").encode("ascii")
            and parts[3] == self.pending_transfer[0].encode("ascii")
            and re.fullmatch(rb"[0-9]{1,5}", parts[4])
            and int(parts[4]) == self.expected_frame_ack
            and (not self.expected_icon_reference or parts[5] in (b"HIT", b"MISS"))
        ):
            if self.expected_icon_reference and parts[5] == b"HIT":
                while self.pending_frames and self.pending_frames[0].startswith(b"DREAMPAD/1 ICON_BLOB "):
                    self.pending_frames.popleft()
            self.expected_frame_ack = None
            self.expected_icon_reference = False
            self.pending_page_cache = False
            self.transfer_deadline = time.monotonic() + 10
            self.send_next_frame()
            return
        if (
            self.pending_transfer is not None and len(parts) == 5
            and parts[:2] == [b"DREAMPAD/1", b"PAGE_ERROR"]
            and parts[2] == (self.session_nonce or "").encode("ascii")
            and parts[3] == self.pending_transfer[0].encode("ascii")
            and parts[4] in (b"icon-checksum", b"invalid-page", b"cache-unavailable", b"superseded",
                             b"local-pending")
        ):
            self.pending_transfer = None
            self.pending_frames.clear()
            self.flow_control = False
            self.expected_frame_ack = None
            self.expected_icon_reference = False
            self.pending_page_cache = False
            self.page_transfer_started_ns = None
            self.page_cache_query_started_ns = None
            self.transfer_deadline = 0
            self.transfer_timer.stop()
            if parts[4] == b"icon-checksum":
                self.page_send_error.emit("Page transfer failed: device rejected the icon checksum.")
            elif parts[4] == b"cache-unavailable":
                self.page_send_error.emit("Page prefetch failed: device could not store the page in cache.")
            elif parts[4] == b"superseded":
                self.page_send_error.emit("Page transfer failed: superseded by local navigation.")
            elif parts[4] == b"local-pending":
                self.page_send_error.emit("Page transfer failed: waiting for local navigation synchronization.")
            else:
                self.page_send_error.emit("Page transfer failed: device rejected incomplete or invalid page data.")
            return
        if (
            self.port.isOpen() and self.connected and "page-menu-close-v1" in self.capabilities
            and self.session_nonce is not None and len(parts) == 4
            and parts[:2] == [b"DREAMPAD/1", b"PAGE_MENU_CLOSED"]
            and parts[2] == self.session_nonce.encode("ascii")
            and re.fullmatch(rb"[0-9a-f]{32}", parts[3])
        ):
            self.page_menu_closed.emit(parts[3].decode("ascii"))
            return
        if (
            self.port.isOpen() and self.connected and "page-menu-v1" in self.capabilities
            and self.session_nonce is not None and len(parts) == 5
            and parts[:2] == [b"DREAMPAD/1", b"PAGE_LIST_REQUEST"]
            and parts[2] == self.session_nonce.encode("ascii")
            and re.fullmatch(rb"[0-9a-f]{32}", parts[3])
            and re.fullmatch(rb"[0-9]{1,9}", parts[4])
        ):
            self.page_list_requested.emit(parts[3].decode("ascii"), int(parts[4]))
            return
        if (
            self.port.isOpen() and self.connected and "page-menu-v1" in self.capabilities
            and self.session_nonce is not None and len(parts) == 6
            and parts[:2] == [b"DREAMPAD/1", b"PAGE_SELECT"]
            and parts[2] == self.session_nonce.encode("ascii")
            and re.fullmatch(rb"[0-9a-f]{32}", parts[3])
            and re.fullmatch(rb"[0-9a-f]{32}", parts[4])
            and re.fullmatch(rb"[0-9]{1,9}", parts[5])
        ):
            self.page_selected.emit(parts[3].decode("ascii"), parts[4].decode("ascii"), int(parts[5]))
            return
        if (
            self.port.isOpen() and self.connected and "profile-menu-v1" in self.capabilities
            and self.session_nonce is not None and len(parts) == 5
            and parts[:2] == [b"DREAMPAD/1", b"PROFILE_LIST_REQUEST"]
            and parts[2] == self.session_nonce.encode("ascii")
            and re.fullmatch(rb"[0-9a-f]{32}", parts[3])
            and re.fullmatch(rb"[0-9]{1,9}", parts[4])
        ):
            self.profile_list_requested.emit(parts[3].decode("ascii"), int(parts[4]))
            return
        if (
            self.port.isOpen() and self.connected and "profile-menu-v1" in self.capabilities
            and self.session_nonce is not None and len(parts) == 6
            and parts[:2] == [b"DREAMPAD/1", b"PROFILE_SELECT"]
            and parts[2] == self.session_nonce.encode("ascii")
            and re.fullmatch(rb"[0-9a-f]{32}", parts[3])
            and re.fullmatch(rb"[0-9a-f]{32}", parts[4])
            and re.fullmatch(rb"[0-9]{1,9}", parts[5])
        ):
            self.profile_requested.emit(parts[3].decode("ascii"), parts[4].decode("ascii"), int(parts[5]))
            return
        if (
            self.port.isOpen() and self.connected and "home-nav-v1" in self.capabilities
            and self.session_nonce is not None and len(parts) == 4
            and parts[:2] == [b"DREAMPAD/1", b"HOME_REQUEST"]
            and parts[2] == self.session_nonce.encode("ascii")
            and re.fullmatch(rb"[0-9a-f]{32}", parts[3])
        ):
            self.home_requested.emit(parts[3].decode("ascii"))
            return
        if (
            self.port.isOpen() and self.connected and "page-nav-v1" in self.capabilities
            and self.session_nonce is not None and len(parts) == 5
            and parts[:2] == [b"DREAMPAD/1", b"PAGE_REQUEST"]
            and parts[2] == self.session_nonce.encode("ascii")
            and re.fullmatch(rb"[0-9a-f]{32}", parts[3])
            and re.fullmatch(rb"[0-9]{1,5}", parts[4])
            and int(parts[4]) < 10000
        ):
            self.page_requested.emit(parts[3].decode("ascii"), int(parts[4]))
            return
        if (
            self.port.isOpen() and self.connected and "tile-press-v1" in self.capabilities
            and self.session_nonce is not None and len(parts) == 5
            and parts[:2] == [b"DREAMPAD/1", b"TILE_PRESS"]
            and parts[2] == self.session_nonce.encode("ascii")
            and re.fullmatch(rb"[0-9a-f]{32}", parts[3])
            and re.fullmatch(rb"[0-9]{1,2}", parts[4])
            and int(parts[4]) < PAGE_SIZE
        ):
            self.tile_pressed.emit(parts[3].decode("ascii"), int(parts[4]))
            return
        if (
            self.port.isOpen() and self.connected and "tile-long-v1" in self.capabilities
            and self.session_nonce is not None and len(parts) == 5
            and parts[:2] == [b"DREAMPAD/1", b"TILE_LONG"]
            and parts[2] == self.session_nonce.encode("ascii")
            and re.fullmatch(rb"[0-9a-f]{32}", parts[3])
            and re.fullmatch(rb"[0-9]{1,2}", parts[4]) and int(parts[4]) < PAGE_SIZE
        ):
            self.tile_long_pressed.emit(parts[3].decode("ascii"), int(parts[4]))
            return
        if (
            self.port.isOpen() and self.connected and "home-v1" in self.capabilities
            and self.session_nonce is not None and len(parts) == 5
            and parts[:2] == [b"DREAMPAD/1", b"VOLUME_SET"]
            and parts[2] == self.session_nonce.encode("ascii")
            and re.fullmatch(rb"[0-9a-f]{32}", parts[3])
            and re.fullmatch(rb"[0-9]{1,3}", parts[4]) and int(parts[4]) <= 100
        ):
            self.volume_requested.emit(parts[3].decode("ascii"), int(parts[4]))
            return
        if (
            self.port.isOpen() and self.connected and "home-v1" in self.capabilities
            and self.session_nonce is not None and len(parts) == 5
            and parts[:2] == [b"DREAMPAD/1", b"VOLUME_MUTE"]
            and parts[2] == self.session_nonce.encode("ascii")
            and re.fullmatch(rb"[0-9a-f]{32}", parts[3])
            and parts[4] in (b"0", b"1")
        ):
            self.volume_mute_requested.emit(parts[3].decode("ascii"), parts[4] == b"1")
            return
        if (
            self.awaiting_capabilities is not None and len(parts) >= 3
            and parts[:2] == [b"DREAMPAD/1", b"CAPS"]
            and parts[2] == self.awaiting_capabilities.encode("ascii")
        ):
            self.awaiting_capabilities = None
            values = parts[3:]
            if len(values) > 64 or any(not re.fullmatch(rb"[a-z0-9-]{1,24}", value) for value in values):
                self.capabilities = frozenset()
                self.capabilities_at = 0.0
                self.capabilities_changed.emit(self.capabilities)
                self.status_changed.emit("Device: invalid capability response")
                return
            self.capabilities = frozenset(value.decode("ascii") for value in values)
            self.capabilities_at = time.monotonic()
            self.sync_long_press()
            self.capabilities_changed.emit(self.capabilities)
            self.sync_clock()
            self.sync_theme()
            self.sync_page_display()
            self.sync_header_clock_size()
            self.sync_date()
            self.start_deferred_page()
            self.sync_footer_navigation()
            if "home-v1" in self.capabilities:
                self.volume_sync_requested.emit()
            return
        if (
            self.pending_transfer is not None and len(parts) == 5
            and parts[:2] == [b"DREAMPAD/1", b"PAGE_OK"]
            and parts[2] == (self.session_nonce or "").encode("ascii")
            and parts[3] == self.pending_transfer[0].encode("ascii")
            and not self.pending_frames and self.expected_frame_ack is None and not self.pending_page_cache
            and parts[4].isdigit()
            and int(parts[4]) == self.pending_transfer[1]
        ):
            if self.page_transfer_started_ns is not None:
                elapsed_us = (time.perf_counter_ns() - self.page_transfer_started_ns) // 1000
                _logger.info(
                    "DREAMPAD_PERF event=page_complete cache=%s elapsed_us=%d page_index=%d",
                    self.page_cache_result, elapsed_us, int(parts[4]),
                )
            self.page_transfer_started_ns = None
            self.page_cache_query_started_ns = None
            self.pending_transfer = None
            self.transfer_deadline = 0
            self.flow_control = False
            now = time.monotonic()
            self.capabilities_at = now
            self.sync_page_display()
            self.sync_header_clock_size()
            self.page_sent.emit(f"Page {int(parts[4]) + 1} sent to display.")
            if now - self.sent_at >= 1:
                self.poll()
            return
        if (
            self.awaiting_info is not None and len(parts) >= 3 and parts[:2] == [b"DREAMPAD/1", b"INFO"]
            and parts[2] == self.awaiting_info.encode("ascii")
        ):
            self.awaiting_info = None
            info = parse_info(parts[3:])
            if info is None:
                self.info = None
                self.invalid_info = True
                self.info_error.emit("Device info: invalid response")
            else:
                self.info = info
                self.info_at = time.monotonic()
                self.invalid_info = False
                self.info_changed.emit(info)
            return
        if (
            self.awaiting_metrics is None or len(parts) < 3 or parts[:2] != [b"DREAMPAD/1", b"STAT"]
            or parts[2] != self.awaiting_metrics.encode("ascii")
        ):
            return
        self.awaiting_metrics = None
        metrics = parse_metrics(parts[3:])
        if metrics is None:
            self.metrics = None
            self.invalid_metrics = True
            self.metrics_error.emit("Telemetry: invalid device response")
            return
        self.metrics = metrics
        self.metrics_at = time.monotonic()
        self.invalid_metrics = False
        self.metrics_changed.emit(self.metrics)

    def on_error(self, error: QSerialPort.SerialPortError) -> None:
        if error != QSerialPort.SerialPortError.NoError and self.port.isOpen():
            message = self.port.errorString()
            self.close()
            self.status_changed.emit(f"Device: {self.transport_name()} error: {message}")

    def sync_clock(self) -> None:
        if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                or "clock-v1" not in self.capabilities or self.clock_synced_nonce == self.session_nonce):
            return
        frame = f"DREAMPAD/1 TIME {self.session_nonce} {time.strftime('%H:%M:%S')}\n".encode("ascii")
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.close()
            self.status_changed.emit(f"Device: clock synchronization failed: {error}")
            return
        self.clock_synced_nonce = self.session_nonce

    def set_theme(self, theme: str) -> None:
        if theme not in ("light", "dark"):
            raise ValueError("Unsupported device theme.")
        self.device_theme = theme
        self.sync_theme()

    def sync_theme(self) -> None:
        if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                or "theme-v1" not in self.capabilities
                or self.synced_theme == (self.session_nonce, self.device_theme)):
            return
        frame = f"DREAMPAD/1 THEME {self.session_nonce} {self.device_theme}\n".encode("ascii")
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.close()
            self.status_changed.emit(f"Device: theme synchronization failed: {error}")
            return
        self.synced_theme = (self.session_nonce, self.device_theme)

    def set_page_display(self, mode: str) -> None:
        if mode not in ("name", "number", "both"):
            raise ValueError("Unsupported device page display.")
        self.page_display = mode
        self.sync_page_display()

    def sync_page_display(self) -> None:
        if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                or "page-display-v1" not in self.capabilities or self.pending is not None
                or self.pending_transfer is not None or self.pending_page_display is not None
                or self.pending_header_clock_size is not None
                or self.synced_page_display == (self.session_nonce, self.page_display)):
            return
        frame = f"DREAMPAD/1 PAGE_DISPLAY {self.session_nonce} {self.page_display}\n".encode("ascii")
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.close()
            self.page_display_error.emit(f"Device: page display synchronization failed: {error}")
            return
        self.pending_page_display = (self.session_nonce, self.page_display, time.monotonic() + 3)

    def set_header_clock_size(self, size: str) -> None:
        if size not in ("50", "75", "100"):
            raise ValueError("Unsupported header clock size.")
        self.header_clock_size = size
        self.sync_header_clock_size()

    def sync_header_clock_size(self) -> None:
        if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                or "header-clock-size-v1" not in self.capabilities or self.pending is not None
                or self.pending_transfer is not None or self.pending_footer_transfer is not None
                or self.pending_page_display is not None or self.pending_header_clock_size is not None
                or self.synced_header_clock_size == (self.session_nonce, self.header_clock_size)):
            return
        frame = f"DREAMPAD/1 HEADER_CLOCK_SIZE {self.session_nonce} {self.header_clock_size}\n".encode("ascii")
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.close()
            self.header_clock_size_error.emit(f"Device: header clock size synchronization failed: {error}")
            return
        self.pending_header_clock_size = (self.session_nonce, self.header_clock_size, time.monotonic() + 3)

    def sync_date(self) -> None:
        if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                or "home-v1" not in self.capabilities or self.date_synced_nonce == self.session_nonce):
            return
        frame = f"DREAMPAD/1 DATE {self.session_nonce} {time.strftime('%Y-%m-%d')}\n".encode("ascii")
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.close()
            self.status_changed.emit(f"Device: date synchronization failed: {error}")
            return
        self.date_synced_nonce = self.session_nonce

    def set_footer_navigation(self, buttons: tuple[FooterButton, FooterButton]) -> None:
        if len(buttons) != 2 or any(not isinstance(button, FooterButton) for button in buttons):
            raise ValueError("Exactly two footer navigation buttons are required.")
        if buttons == self.footer_buttons:
            self.sync_footer_navigation()
            return
        self.footer_buttons = buttons
        self.synced_footer = None
        self.sync_footer_navigation()

    def sync_footer_navigation(self) -> None:
        if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                or "footer-nav-v1" not in self.capabilities
                or self.pending is not None or self.pending_transfer is not None
                or self.pending_footer_transfer is not None
                or self.pending_header_clock_size is not None
                or ("footer-state-v1" in self.capabilities and self.awaiting_footer_state is not None
                    and self.awaiting_footer_state[0] == self.session_nonce)
                or self.synced_footer == (self.session_nonce, self.footer_buttons)):
            return
        transfer_id = uuid4().hex
        try:
            frames = encode_footer_frames(
                self.session_nonce, transfer_id, self.footer_buttons, icon_base=self.icon_base,
            )
        except (OSError, UnicodeError, ValueError) as exc:
            self.page_send_error.emit(f"Cannot prepare footer navigation: {exc}")
            return
        self.pending_footer_transfer = transfer_id
        self.pending_footer_buttons = self.footer_buttons
        self.pending_footer_frames = deque(frames)
        self.footer_transfer_deadline = time.monotonic() + 10
        self.send_next_footer_frame()

    def send_next_footer_frame(self) -> None:
        if self.pending_footer_transfer is None or not self.pending_footer_frames or not self.port.isOpen():
            return
        frame = self.pending_footer_frames.popleft()
        parts = frame.rstrip(b"\n").split(b" ")
        commit = parts[1] == b"FOOTER_COMMIT"
        self.pending_footer_sequence = None if commit else int(parts[4])
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.pending_footer_transfer = None
            self.pending_footer_frames.clear()
            self.pending_footer_sequence = None
            self.pending_footer_buttons = None
            if self.deferred_page is not None:
                self.deferred_page = None
                self.pending_transfer = None
            self.page_send_error.emit(f"{self.transport_name()} footer navigation transfer failed: {error}")
        elif commit:
            self.footer_transfer_deadline = time.monotonic() + 10
        elif self.pending_footer_frames:
            self.footer_transfer_deadline = time.monotonic() + 10

    def sync_long_press(self) -> None:
        if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                or not {"tile-long-v1", "tile-state-v1"}.issubset(self.capabilities)
                or self.long_press_subscribed):
            return
        frame = f"DREAMPAD/1 TILE_EVENTS {self.session_nonce} 1\n".encode("ascii")
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.close()
            self.status_changed.emit(f"Device: long-press subscription failed: {error}")
            return
        self.long_press_subscribed = True

    def send_tile_state(self, transfer_id: str, slot: int, state: str) -> bool:
        if (not re.fullmatch(r"[0-9a-f]{32}", transfer_id) or not 0 <= slot < PAGE_SIZE
                or state not in ("NONE", "EMPTY", "READY", "BUSY", "ERROR", "CONFIRM")):
            raise ValueError("Invalid tile state.")
        if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                or "tile-state-v1" not in self.capabilities or self.pending_transfer is not None
                or self.pending is not None):
            return False
        frame = f"DREAMPAD/1 TILE_STATE {self.session_nonce} {transfer_id} {slot} {state}\n".encode("ascii")
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.close()
            self.status_changed.emit(f"Device: tile state synchronization failed: {error}")
            return False
        return True

    def send_profile_menu_frames(self, frames: list[str]) -> None:
        if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                or "profile-menu-v1" not in self.capabilities or self.pending_transfer is not None
                or self.pending is not None):
            return
        payload = "".join(frames).encode("ascii")
        if self.port.write(payload) != len(payload):
            error = self.port.errorString()
            self.close()
            self.status_changed.emit(f"Device: profile menu synchronization failed: {error}")

    def send_health(self, transfer_id: str, enabled: frozenset[str], sample: HealthSample) -> None:
        if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                or "health-v1" not in self.capabilities or self.pending_transfer is not None
                or self.pending is not None):
            return
        if not re.fullmatch(r"[0-9a-f]{32}", transfer_id):
            raise ValueError("Invalid health page token.")
        values = (("cpu", sample.cpu), ("ram", sample.ram), ("gpu", sample.gpu),
                  ("network", sample.network), ("disk", sample.disks))
        mask = sum(1 << index for index, (name, _) in enumerate(values) if name in enabled)
        valid = sum(1 << index for index, (name, value) in enumerate(values) if name in enabled and value is not None)
        cpu = round(sample.cpu * 10) if valid & 1 and sample.cpu is not None else 0
        ram = tuple(value // 1048576 for value in sample.ram) if valid & 2 and sample.ram else (0, 0)
        gpu = tuple(value // 1048576 for value in sample.gpu) if valid & 4 and sample.gpu else (0, 0)
        net = tuple(value // 1024 for value in sample.network) if valid & 8 and sample.network else (0, 0)
        disks = sample.disks if valid & 16 and sample.disks is not None else ()
        if len(disks) > 64:
            raise ValueError("Too many local disks to send.")
        numbers = (mask, valid, cpu, *ram, *gpu, *net, len(disks))
        if any(not 0 <= value <= 0xffffffff for value in numbers):
            raise ValueError("Computer health value is out of range.")
        prefix = f"DREAMPAD/1 {{}} {self.session_nonce} {transfer_id} "
        frames = [prefix.format("HEALTH") + " ".join(str(value) for value in numbers) + "\n"]
        for index, (mount, used, total) in enumerate(disks):
            encoded_mount = mount.encode("utf-8")
            if not encoded_mount or len(encoded_mount) > 128 or any(value < 32 or value == 127 for value in encoded_mount):
                raise ValueError(f"Unsupported local disk mount point: {mount}")
            used_mb, total_mb = used // 1048576, total // 1048576
            if not 0 <= used_mb <= total_mb <= 0xffffffff:
                raise ValueError(f"Disk usage is out of range: {mount}")
            frames.append(prefix.format("HDISK") + f"{index} {encoded_mount.hex()} {used_mb} {total_mb}\n")
        payload = "".join(frames).encode("ascii")
        if self.port.write(payload) != len(payload):
            error = self.port.errorString()
            self.close()
            self.status_changed.emit(f"Device: computer health synchronization failed: {error}")
            return
    def send_device_health(self, transfer_id: str, enabled: frozenset[str]) -> None:
        if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                or "device-health-v1" not in self.capabilities or self.pending_transfer is not None
                or self.pending is not None):
            return
        if not re.fullmatch(r"[0-9a-f]{32}", transfer_id) or not enabled <= {"cpu", "memory", "sd"}:
            raise ValueError("Invalid device health options.")
        mask = sum(1 << index for index, key in enumerate(("cpu", "memory", "sd")) if key in enabled)
        frame = f"DREAMPAD/1 DEVICE_HEALTH {self.session_nonce} {transfer_id} {mask}\n".encode("ascii")
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.close()
            self.status_changed.emit(f"Device: device health synchronization failed: {error}")

    def send_volume(self, transfer_id: str, value: int, enabled: bool, muted: bool) -> None:
        if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                or "home-v1" not in self.capabilities or self.pending_transfer is not None or self.pending is not None):
            return
        if not re.fullmatch(r"[0-9a-f]{32}", transfer_id) or not -1 <= value <= 100:
            raise ValueError("Invalid volume synchronization.")
        frame = (f"DREAMPAD/1 VOLUME {self.session_nonce} {transfer_id} "
                 f"{value} {int(enabled and value >= 0)} {int(muted)}\n").encode("ascii")
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.close()
            self.status_changed.emit(f"Device: volume synchronization failed: {error}")
            return
        ready = f"DREAMPAD/1 VOLUME_MUTE_READY {self.session_nonce} {transfer_id}\n".encode("ascii")
        if self.port.write(ready) != len(ready):
            error = self.port.errorString()
            self.close()
            self.status_changed.emit(f"Device: volume mute synchronization failed: {error}")

    def _encode_page_frames(
        self, nonce: str, transfer_id: str, page_index: int, page_count: int,
        page: Page, buttons: tuple[Button, ...], *, icon_base: Path | None = None,
        fast_icons: bool = False, cache_icons: bool = False, fast_reference: bool = False,
        clock_supported: bool = False, home: bool = False, icon_background: str | None = None,
    ) -> list[bytes]:
        return encode_page_frames(
            nonce, transfer_id, page_index, page_count, page, buttons,
            icon_base=icon_base, fast_icons=fast_icons, cache_icons=cache_icons,
            fast_reference=fast_reference, clock_supported=clock_supported, home=home,
            icon_background=icon_background,
        )

    def start_deferred_page(self) -> None:
        if (self.deferred_page is None or self.pending_transfer is None or self.session_nonce is None
                or self.pending_footer_transfer is not None):
            return
        page, page_count, buttons, home = self.deferred_page
        transfer_id, page_index = self.pending_transfer
        self.deferred_page = None
        if "page-v1" not in self.capabilities:
            self.pending_transfer = None
            self.page_send_error.emit("Connected firmware does not support profile-page display.")
            return
        if home and "home-v1" not in self.capabilities:
            self.pending_transfer = None
            self.page_send_error.emit("Connected firmware does not support Home; update the firmware.")
            return
        if page.kind == "health" and "health-v1" not in self.capabilities:
            self.pending_transfer = None
            self.page_send_error.emit("Connected firmware does not support computer health; update the firmware.")
            return
        if ((home and page_index != 0) or (page.kind == "health" and page_index != 1)) and "profile-menu-v1" not in self.capabilities:
            self.pending_transfer = None
            self.page_send_error.emit("Connected firmware does not support reordered special pages; update the firmware.")
            return
        if page_needs_icons(page, buttons) and not {"icon-raw-v1", "icon-fit-v1", "page-flow-v1"}.issubset(self.capabilities):
            self.pending_transfer = None
            self.page_send_error.emit("Connected firmware does not support device icons; update the firmware.")
            return
        self.flow_control = "page-flow-v1" in self.capabilities
        self.fast_icons = self.flow_control and "icon-bulk-v1" in self.capabilities
        self.cache_icons = self.fast_icons and bool({"icon-cache-v1", "icon-cache-v2"} & self.capabilities)
        self.expected_frame_ack = None
        self.expected_icon_reference = False
        self.next_frame_sequence = 0
        encode_started_ns = time.perf_counter_ns()
        try:
            frames = self._encode_page_frames(
                self.session_nonce, transfer_id, page_index, page_count, page, buttons,
                icon_base=self.icon_base, fast_icons=self.fast_icons, cache_icons=self.cache_icons,
                fast_reference=self.cache_icons and "icon-cache-v2" in self.capabilities,
                clock_supported="clock-v1" in self.capabilities,
                home=home,
                icon_background=("#0b112b" if self.device_theme == "dark" else "#f2f5ff")
                if "icon-background-v1" in self.capabilities else None,
            )
        except (UnicodeError, ValueError) as exc:
            self.pending_transfer = None
            self.flow_control = False
            self.page_send_error.emit(f"Cannot send page: {exc}")
            return
        self.pending_frames = deque(frames)
        self.page_transfer_started_ns = encode_started_ns
        self.page_cache_query_started_ns = None
        self.page_cache_result = "bypass"
        _logger.info(
            "DREAMPAD_PERF event=page_encode duration_us=%d frame_count=%d encoded_bytes=%d page_index=%d",
            (time.perf_counter_ns() - encode_started_ns) // 1000,
            len(frames), sum(map(len, frames)), page_index,
        )
        self.transfer_deadline = time.monotonic() + 10
        if not self.flow_control:
            self.transfer_timer.start()
        self.start_page_frames()

    def send_page(self, page: Page, page_index: int, page_count: int, buttons: tuple[Button, ...],
                  *, home: bool = False) -> None:
        if not self.port.isOpen() or not self.connected or self.session_nonce is None:
            self.page_send_error.emit(f"Connect to the {self.transport_name()} device before sending a page.")
            return
        if "page-v1" not in self.capabilities:
            self.page_send_error.emit("Connected firmware does not support profile-page display.")
            return
        if not home and page.kind != "health" and "grid-20-v1" not in self.capabilities:
            self.page_send_error.emit("Connected firmware does not support the 20-button layout; update the firmware.")
            return
        if home and "home-v1" not in self.capabilities:
            self.page_send_error.emit("Connected firmware does not support Home; update the firmware.")
            return
        if page.kind == "health" and "health-v1" not in self.capabilities:
            self.page_send_error.emit("Connected firmware does not support computer health; update the firmware.")
            return
        if ((home and page_index != 0) or (page.kind == "health" and page_index != 1)) and "profile-menu-v1" not in self.capabilities:
            self.page_send_error.emit("Connected firmware does not support reordered special pages; update the firmware.")
            return
        if self.pending_transfer is not None:
            self.page_send_error.emit("Wait for the current page transfer to finish.")
            return
        if page_needs_icons(page, buttons) and not {"icon-raw-v1", "icon-fit-v1", "page-flow-v1"}.issubset(self.capabilities):
            self.page_send_error.emit("Connected firmware does not support device icons; update the firmware.")
            return
        transfer_id = uuid4().hex
        if self.pending_footer_transfer is not None:
            self.pending_transfer = (transfer_id, page_index)
            self.deferred_page = (page, page_count, buttons, home)
            self.transfer_deadline = time.monotonic() + 20
            return
        self.fast_icons = {"icon-bulk-v1", "page-flow-v1"}.issubset(self.capabilities)
        self.cache_icons = self.fast_icons and bool({"icon-cache-v1", "icon-cache-v2"} & self.capabilities)
        encode_started_ns = time.perf_counter_ns()
        try:
            frames = self._encode_page_frames(
                self.session_nonce, transfer_id, page_index, page_count, page, buttons,
                icon_base=self.icon_base, fast_icons=self.fast_icons, cache_icons=self.cache_icons,
                fast_reference=self.cache_icons and "icon-cache-v2" in self.capabilities,
                clock_supported="clock-v1" in self.capabilities,
                home=home,
                icon_background=("#0b112b" if self.device_theme == "dark" else "#f2f5ff")
                if "icon-background-v1" in self.capabilities else None,
            )
        except (UnicodeError, ValueError) as exc:
            self.page_send_error.emit(f"Cannot send page: {exc}")
            return
        self.page_transfer_started_ns = encode_started_ns
        self.page_cache_query_started_ns = None
        self.page_cache_result = "bypass"
        _logger.info(
            "DREAMPAD_PERF event=page_encode duration_us=%d frame_count=%d encoded_bytes=%d page_index=%d",
            (time.perf_counter_ns() - encode_started_ns) // 1000,
            len(frames), sum(map(len, frames)), page_index,
        )
        self.pending_transfer = (transfer_id, page_index)
        self.flow_control = "page-flow-v1" in self.capabilities
        self.expected_frame_ack = None
        self.expected_icon_reference = False
        self.next_frame_sequence = 0
        self.transfer_deadline = time.monotonic() + 10
        if self.pending is not None:
            self.deferred_page = (page, page_count, buttons, home)
        else:
            self.pending_frames = deque(frames)
            if not self.flow_control:
                self.transfer_timer.start()
            self.start_page_frames()

    def start_page_frames(self) -> None:
        if (
            self.pending_transfer is not None
            and self.session_nonce is not None and "page-cache-v1" in self.capabilities
            and self.flow_control and self.cache_icons
        ):
            key = page_cache_key(self.pending_frames)
            frame = f"DREAMPAD/1 PAGE_LOAD {self.session_nonce} {self.pending_transfer[0]} {key}\n".encode("ascii")
            self.pending_page_cache = True
            self.page_cache_query_started_ns = time.perf_counter_ns()
            if self.port.write(frame) != len(frame):
                error = self.port.errorString()
                self.pending_page_cache = False
                self.page_cache_query_started_ns = None
                self.pending_frames.clear()
                self.pending_transfer = None
                self.flow_control = False
                self.page_send_error.emit(f"{self.transport_name()} page transfer failed: {error}")
            return
        self.send_next_frame()

    def set_display_brightness(self, value: int) -> None:
        if not 20 <= value <= 100:
            raise ValueError("Display brightness must be between 20 and 100.")
        if not self.port.isOpen() or not self.connected or self.session_nonce is None or "display-dim-v1" not in self.capabilities:
            self.display_brightness_error.emit("Display brightness is unavailable on this device.")
            return
        if self.pending is not None or self.pending_transfer is not None or self.pending_display_brightness is not None:
            self.display_brightness_error.emit("Wait for the current device operation to finish.")
            return
        frame = f"DREAMPAD/1 DISPLAY_BRIGHTNESS {self.session_nonce} {value}\n".encode("ascii")
        if self.port.write(frame) != len(frame):
            self.display_brightness_error.emit(f"Cannot set display brightness: {self.port.errorString()}")
            return
        self.pending_display_brightness = (self.session_nonce, value, time.monotonic() + 3)

    def send_next_frame(self) -> None:
        if not self.pending_frames or not self.port.isOpen():
            self.transfer_timer.stop()
            return
        if self.flow_control and self.expected_frame_ack is not None:
            return
        frame = self.pending_frames.popleft()
        self.expected_icon_reference = frame.startswith((b"DREAMPAD/1 ICON_REF ", b"DREAMPAD/1 ICON_TILE "))
        if self.flow_control and self.pending_frames:
            self.expected_frame_ack = self.next_frame_sequence
            self.next_frame_sequence += 1
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.pending_frames.clear()
            self.pending_transfer = None
            self.flow_control = False
            self.expected_frame_ack = None
            self.expected_icon_reference = False
            self.transfer_timer.stop()
            self.page_send_error.emit(f"{self.transport_name()} page transfer failed: {error}")
        elif not self.pending_frames:
            self.transfer_timer.stop()
