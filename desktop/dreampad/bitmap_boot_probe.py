"""USB operations for immutable startup bitmaps."""

import re
import time
from uuid import uuid4

from PySide6.QtCore import QTimer, Signal

from .experimental_pin_probe import ExperimentalPinProbe


_TOKEN = re.compile(r"[0-9a-f]{32}\Z")
_KEY = re.compile(r"[0-9a-f]{64}\Z")


class BitmapBootProbe(ExperimentalPinProbe):
    bitmap_state_received = Signal(object)
    bitmap_local_map_received = Signal(object)
    bitmap_begin_received = Signal(int)
    bitmap_error = Signal(str)
    bitmap_footer_requested = Signal(str, str, int)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.bitmap_ready = False
        self.bitmap_capability_seen = False
        self._bitmap_operation: tuple[str, str, int | None] | None = None
        self._bitmap_candidate: tuple[str, int, str] | None = None
        self._bitmap_displayed: tuple[str, int, str] | None = None
        self._bitmap_queued_footer: tuple[int, str, str, int] | None = None
        self._bitmap_queued_page: tuple[int, str, int] | None = None
        self._bitmap_connection_epoch = 0
        self._bitmap_timer = QTimer(self)
        self._bitmap_timer.setSingleShot(True)
        self._bitmap_timer.timeout.connect(self._bitmap_timeout)
        self.capabilities_changed.connect(self._bitmap_capabilities)
        self.page_sent.connect(self._bitmap_page_confirmed)
        self.page_send_error.connect(self._bitmap_page_error)
        self.prefetch_finished.connect(self._bitmap_flush_footer)
        self.prefetch_finished.connect(self._bitmap_flush_page)

    def _bitmap_capabilities(self, capabilities: frozenset[str]) -> None:
        if "bitmap-boot-v1" in capabilities:
            self.bitmap_capability_seen = True
        elif self.bitmap_capability_seen:
            self.bitmap_ready = False

    def _bitmap_timeout(self) -> None:
        if self._bitmap_operation is not None:
            self._bitmap_operation = None
            self.bitmap_error.emit("Device did not acknowledge bitmap initialization.")

    def _write_bitmap_operation(self, kind: str, frame: bytes, slot: int | None = None) -> None:
        if (self._bitmap_operation is not None or not self.port.isOpen() or not self.connected
                or self.session_nonce is None or self.pending is not None or self.pending_transfer is not None
                or self.pending_footer_transfer is not None or self.prefetch_active
                or self.pin_active or "bitmap-boot-v1" not in self.capabilities):
            raise RuntimeError("Bitmap initialization is unavailable while the device is busy.")
        nonce = self.session_nonce
        self._bitmap_operation = (kind, nonce, slot)
        if self.port.write(frame) != len(frame):
            self._bitmap_operation = None
            error = self.port.errorString()
            self.close()
            raise OSError(f"Cannot send bitmap command: {error}")
        self._bitmap_timer.start(10000)

    def request_bitmap_state(self) -> None:
        nonce = self.session_nonce
        if nonce is None:
            raise RuntimeError("Bitmap status requires a connected session.")
        self._write_bitmap_operation("status", f"DREAMPAD/1 BITMAP_STATUS {nonce}\n".encode("ascii"))

    def begin_bitmap(self, slot: int, key: str) -> None:
        nonce = self.session_nonce
        if nonce is None or slot not in (0, 1) or not _KEY.fullmatch(key):
            raise ValueError("Invalid bitmap initialization identity.")
        self._write_bitmap_operation(
            "begin", f"DREAMPAD/1 BITMAP_BEGIN {nonce} {slot} {key}\n".encode("ascii"), slot,
        )

    def send_bitmap_local_map(self, key0: str, index0: int, key1: str, index1: int, count: int) -> None:
        nonce = self.session_nonce
        if (nonce is None or not self.port.isOpen() or not self.connected
                or "bitmap-local-v1" not in self.capabilities or not _KEY.fullmatch(key0)
                or not _KEY.fullmatch(key1) or not 0 <= index0 < count <= 10000
                or not 0 <= index1 < count or index0 == index1):
            raise ValueError("Invalid local bitmap mapping.")
        frame = f"DREAMPAD/1 BITMAP_LOCAL_MAP {nonce} {key0} {index0} {key1} {index1} {count}\n".encode("ascii")
        if self.port.write(frame) != len(frame):
            raise OSError(f"Cannot send local bitmap mapping: {self.port.errorString()}")

    def acknowledge_local_bitmap(self, boot_id: str, transfer: str) -> None:
        nonce = self.session_nonce
        if (nonce is None or not self.port.isOpen() or not self.connected
                or "bitmap-local-v1" not in self.capabilities
                or not _TOKEN.fullmatch(boot_id) or not _TOKEN.fullmatch(transfer)):
            raise ValueError("Invalid local bitmap acknowledgement.")
        frame = f"DREAMPAD/1 BITMAP_LOCAL_ACK {nonce} {boot_id} {transfer}\n".encode("ascii")
        if self.port.write(frame) != len(frame):
            raise OSError(f"Cannot acknowledge locally displayed bitmap: {self.port.errorString()}")

    def send_bitmap_page(self, slot: int, key: str, revision: str, index: int, count: int) -> bool:
        nonce = self.session_nonce
        if (not self.bitmap_ready or nonce is None or slot not in (0, 1) or not _KEY.fullmatch(key)
                or not _TOKEN.fullmatch(revision) or not 0 <= index < count <= 10000
                or not self.port.isOpen() or not self.connected or self.pending is not None
                or self.pending_transfer is not None or self.pending_footer_transfer is not None
                or self.pending_page_display is not None or self.pending_header_clock_size is not None
                or self.pending_display_brightness is not None or self.awaiting_footer_state is not None
                or self.prefetch_active or self.pin_active or self._bitmap_operation is not None):
            return False
        transfer = uuid4().hex
        frame = f"DREAMPAD/1 BITMAP_SHOW {nonce} {transfer} {slot} {key} {index} {count}\n".encode("ascii")
        self._bitmap_candidate = (transfer, slot, revision)
        self.pending_transfer = (transfer, index)
        self.pending_frames.clear()
        self.pending_page_cache = True
        self.flow_control = True
        self.expected_frame_ack = None
        self.page_transfer_started_ns = time.perf_counter_ns()
        self.page_cache_query_started_ns = self.page_transfer_started_ns
        self.page_cache_result = "bitmap"
        self.transfer_deadline = time.monotonic() + 10
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self._bitmap_candidate = None
            self.pending_transfer = None
            self.pending_page_cache = False
            self.flow_control = False
            self.page_send_error.emit(f"Cannot display cached bitmap: {error}")
            return False
        return True

    def send_page(self, *args, **kwargs) -> None:
        self._bitmap_candidate = None
        super().send_page(*args, **kwargs)

    def _bitmap_page_confirmed(self, _message: str) -> None:
        self._bitmap_displayed = self._bitmap_candidate
        self._bitmap_candidate = None

    def _bitmap_page_error(self, _message: str) -> None:
        self._bitmap_candidate = None
        self._bitmap_displayed = None
        self._bitmap_queued_footer = None

    def _bitmap_flush_footer(self, _cancelled: bool) -> None:
        queued = self._bitmap_queued_footer
        if queued is None:
            return
        if self.pending is not None or self.awaiting_footer_state is not None or self.prefetch_active:
            return
        self._bitmap_queued_footer = None
        epoch, transfer, revision, slot = queued
        if (self._bitmap_connection_epoch == epoch and self.port.isOpen() and self.connected
                and self._bitmap_displayed is not None
                and (transfer, revision) == (self._bitmap_displayed[0], self._bitmap_displayed[2])
                and self.pending_transfer is None):
            self.bitmap_footer_requested.emit(transfer, revision, slot)
        else:
            self.bitmap_error.emit("Cached footer request became stale.")

    def _bitmap_flush_page(self, _cancelled: bool = False) -> None:
        queued = self._bitmap_queued_page
        if queued is None or any((
            self.pending is not None, self.awaiting_footer_state is not None,
            self.pending_transfer is not None, self.pending_footer_transfer is not None,
            self.pending_page_display is not None, self.pending_header_clock_size is not None,
            self.pending_display_brightness is not None, self.prefetch_active, self.pin_active,
            self._bitmap_operation is not None,
        )):
            return
        self._bitmap_queued_page = None
        epoch, transfer, index = queued
        if epoch == self._bitmap_connection_epoch and self.port.isOpen() and self.connected:
            self.page_requested.emit(transfer, index)
        else:
            self.bitmap_error.emit("Queued page request became stale.")

    def handle_line(self, line: bytes) -> None:
        parts = line.split(b" ")
        operation = self._bitmap_operation
        if (len(parts) >= 3 and parts[:2] == [b"DREAMPAD/1", b"BITMAP_CURRENT"]
                and self.session_nonce is not None and parts[2] == self.session_nonce.encode("ascii")):
            if "bitmap-local-v1" not in self.capabilities:
                return
            if (len(parts) != 13 or not re.fullmatch(rb"[0-9a-f]{32}", parts[3])
                    or parts[8] not in (b"0", b"1")
                    or any(not (re.fullmatch(rb"[0-9a-f]{64}", parts[i])
                                and re.fullmatch(rb"[0-9a-f]{32}", parts[i + 1])
                                or parts[i] == parts[i + 1] == b"-") for i in (4, 6))
                    or not ((parts[9:13] == [b"-", b"-", b"0", b"0"])
                            or (parts[9] in (b"0", b"1") and re.fullmatch(rb"[0-9a-f]{32}", parts[10])
                                and re.fullmatch(rb"[0-9]{1,5}", parts[11])
                                and re.fullmatch(rb"[0-9]{1,5}", parts[12])
                                and 0 <= int(parts[11]) < int(parts[12]) <= 10000))):
                self.bitmap_error.emit("Invalid visible bitmap state received from device.")
                return
            visible = None if parts[9] == b"-" else (
                int(parts[9]), parts[10].decode("ascii"), int(parts[11]), int(parts[12]),
            )
            if operation is not None and operation[0] == "status" and operation[1] == self.session_nonce:
                self._bitmap_timer.stop()
                self._bitmap_operation = None
            self.bitmap_state_received.emit((
                parts[3].decode("ascii"), tuple(part.decode("ascii") for part in parts[4:8]),
                parts[8] == b"1", visible,
            ))
            return
        if (len(parts) >= 3 and parts[:2] == [b"DREAMPAD/1", b"BITMAP_LOCAL_MAP_OK"]
                and self.session_nonce is not None and parts[2] == self.session_nonce.encode("ascii")):
            if (len(parts) != 6 or not all(re.fullmatch(rb"[0-9]{1,5}", value) for value in parts[3:])):
                self.bitmap_error.emit("Invalid local bitmap mapping acknowledgement.")
                return
            self.bitmap_local_map_received.emit(tuple(int(value) for value in parts[3:]))
            return
        if (len(parts) >= 3 and parts[:2] == [b"DREAMPAD/1", b"BITMAP_LOCAL_MAP_ERROR"]
                and self.session_nonce is not None and parts[2] == self.session_nonce.encode("ascii")):
            self.bitmap_error.emit("Device rejected the local bitmap mapping.")
            return
        if (len(parts) == 5 and parts[:2] == [b"DREAMPAD/1", b"PAGE_REQUEST"]
                and self.port.isOpen() and self.connected and "page-nav-v1" in self.capabilities
                and self.session_nonce is not None and parts[2] == self.session_nonce.encode("ascii")
                and re.fullmatch(rb"[0-9a-f]{32}", parts[3])
                and re.fullmatch(rb"[0-9]{1,5}", parts[4]) and int(parts[4]) < 10000
                and any((self.pending is not None, self.awaiting_footer_state is not None,
                         self.pending_footer_transfer is not None, self.pending_page_display is not None,
                         self.pending_header_clock_size is not None, self.pending_display_brightness is not None))):
            if self._bitmap_queued_page is not None:
                self.bitmap_error.emit("Another page request is already waiting.")
            else:
                self._bitmap_queued_page = (self._bitmap_connection_epoch, parts[3].decode("ascii"), int(parts[4]))
            return
        if (len(parts) >= 3 and parts[:2] == [b"DREAMPAD/1", b"BITMAP_STATE"]
                and self.session_nonce is not None and parts[2] == self.session_nonce.encode("ascii")):
            if operation is not None and operation[0] == "status" and operation[1] == self.session_nonce:
                self._bitmap_timer.stop()
                self._bitmap_operation = None
            try:
                values = tuple(part.decode("ascii") for part in parts)
            except UnicodeDecodeError:
                self.bitmap_error.emit("Invalid bitmap status received from device.")
                return
            if (len(values) != 9 or not _TOKEN.fullmatch(values[3]) or values[8] not in ("0", "1")
                    or any(not (_KEY.fullmatch(values[i]) and _TOKEN.fullmatch(values[i + 1])
                               or values[i] == values[i + 1] == "-") for i in (4, 6))):
                self.bitmap_error.emit("Invalid bitmap status received from device.")
                return
            if "bitmap-local-v1" not in self.capabilities:
                self.bitmap_state_received.emit((values[3], values[4:8], values[8] == "1"))
            return
        if operation is not None and len(parts) >= 3 and parts[0] == b"DREAMPAD/1":
            kind, nonce, slot = operation
            if parts[2] == nonce.encode("ascii") and parts[1] == b"BITMAP_ERROR":
                self._bitmap_timer.stop()
                self._bitmap_operation = None
                self.bitmap_error.emit("Device rejected bitmap initialization.")
                return
            if (kind == "begin" and slot is not None and parts == [
                    b"DREAMPAD/1", b"BITMAP_BEGIN_OK", nonce.encode("ascii"), str(slot).encode("ascii"),
            ]):
                self._bitmap_timer.stop()
                self._bitmap_operation = None
                self.bitmap_begin_received.emit(slot)
                return
        displayed = self._bitmap_displayed
        if (displayed is not None and len(parts) == 6 and parts[:2] == [b"DREAMPAD/1", b"FOOTER_PRESS_V2"]
                and self.session_nonce is not None and parts[2] == self.session_nonce.encode("ascii")
                and parts[3] == displayed[0].encode("ascii")):
            if parts[4] != displayed[2].encode("ascii") or parts[5] not in (b"0", b"1"):
                self.bitmap_error.emit("Cached footer revision does not match the displayed bitmap.")
                return
            slot = int(parts[5])
            if self.prefetch_active or self.pending is not None or self.awaiting_footer_state is not None:
                if self._bitmap_queued_footer is not None:
                    self.bitmap_error.emit("Another cached footer request is already waiting.")
                else:
                    self._bitmap_queued_footer = (self._bitmap_connection_epoch, displayed[0], displayed[2], slot)
                    if self.prefetch_active:
                        self.cancel_prefetch()
            elif self.pending_transfer is None:
                self.bitmap_footer_requested.emit(displayed[0], displayed[2], slot)
            else:
                self.bitmap_error.emit("Cached footer request received while the device was busy.")
            return
        super().handle_line(line)
        self._bitmap_flush_footer(False)
        self._bitmap_flush_page()

    def poll(self) -> None:
        if self._bitmap_operation is None:
            super().poll()
            self._bitmap_flush_page()

    def close(self) -> None:
        self._bitmap_connection_epoch += 1
        self._bitmap_timer.stop()
        self._bitmap_operation = None
        self._bitmap_candidate = None
        self._bitmap_displayed = None
        self._bitmap_queued_footer = None
        self._bitmap_queued_page = None
        self.bitmap_ready = False
        self.bitmap_capability_seen = False
        super().close()
