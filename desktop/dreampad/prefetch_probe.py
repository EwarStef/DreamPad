import re
import time

from PySide6.QtCore import Signal

from dreampad.device_probe import DeviceProbe, page_cache_key


class PrefetchProbe(DeviceProbe):
    prefetch_finished = Signal(bool)
    priority_ready = Signal()
    prefetch_failed = Signal(str)
    footer_revision_requested = Signal(str, str, int)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.prefetch_active = False
        self.prefetch_cancel_requested = False
        self.prefetch_abort_sent = False
        self.page_send_error.connect(self._prefetch_error)

    def _prefetch_error(self, message):
        if self.prefetch_active:
            self.prefetch_active = False
            self.prefetch_cancel_requested = False
            self.prefetch_abort_sent = False
            self.prefetch_failed.emit(message)

    def required_prefetch_capabilities(self):
        return frozenset({"page-prefetch-v1"})

    def prefetch_ready(self):
        return True

    def begin_prefetch(self, page, index, count, buttons, *, home=False):
        if (self.prefetch_active or self.pending_transfer is not None or self.pending is not None
                or self.pending_footer_transfer is not None or "page-prefetch-v1" not in self.capabilities):
            raise RuntimeError("Prefetch is unavailable while another operation is active")
        self.prefetch_active = True
        self.send_page(page, index, count, buttons, home=home)
        if self.pending_transfer is None:
            self.prefetch_active = False
            raise RuntimeError("Prefetch could not be started")

    def cancel_prefetch(self):
        if not self.prefetch_active:
            self.priority_ready.emit()
            return
        self.prefetch_cancel_requested = True
        if not self.pending_page_cache and self.expected_frame_ack is None and self.pending_frames:
            self.send_next_frame()

    def start_page_frames(self):
        if not self.prefetch_active:
            return super().start_page_frames()
        if not (self.pending_transfer and self.session_nonce and self.flow_control and self.cache_icons):
            raise RuntimeError("Prefetch requires a cache-enabled flow-controlled transfer")
        key = page_cache_key(self.pending_frames)
        frame = f"DREAMPAD/1 PAGE_PREFETCH {self.session_nonce} {self.pending_transfer[0]} {key}\n".encode("ascii")
        self.pending_page_cache = True
        self.page_cache_query_started_ns = time.perf_counter_ns()
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.prefetch_failed.emit(f"Cannot send prefetch request: {error}")
            self.close()

    def send_next_frame(self):
        if not (self.prefetch_active and self.prefetch_cancel_requested and self.pending_frames):
            return super().send_next_frame()
        if self.pending_page_cache or self.expected_frame_ack is not None:
            return
        if not self.pending_transfer or not self.session_nonce:
            raise RuntimeError("Cannot cancel prefetch without a transfer")
        frame = f"DREAMPAD/1 PAGE_ABORT {self.session_nonce} {self.pending_transfer[0]}\n".encode("ascii")
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.prefetch_failed.emit(f"Cannot send prefetch cancellation: {error}")
            self.close()
            return
        self.pending_frames.clear()
        self.prefetch_abort_sent = True
        self.transfer_deadline = time.monotonic() + 10

    def handle_line(self, line):
        parts = line.split(b" ")
        if parts[:2] == [b"DREAMPAD/1", b"FOOTER_PRESS_V2"]:
            if (
                self.port.isOpen() and self.connected
                and {"footer-nav-v1", "footer-revision-v1"}.issubset(self.capabilities)
                and self.session_nonce is not None and len(parts) == 6
                and parts[2] == self.session_nonce.encode("ascii")
                and re.fullmatch(rb"[0-9a-f]{32}", parts[3])
                and re.fullmatch(rb"[0-9a-f]{32}", parts[4])
                and re.fullmatch(rb"[01]", parts[5])
            ):
                self.footer_revision_requested.emit(
                    parts[3].decode("ascii"), parts[4].decode("ascii"), int(parts[5])
                )
            return
        if "footer-revision-v1" in self.capabilities and parts[:2] == [b"DREAMPAD/1", b"FOOTER_PRESS"]:
            return
        if self.prefetch_active and self.pending_transfer and self.session_nonce:
            nonce = self.session_nonce.encode("ascii")
            transfer = self.pending_transfer[0].encode("ascii")
            if self.prefetch_abort_sent and parts == [b"DREAMPAD/1", b"PAGE_ABORTED", nonce, transfer]:
                self._finish_prefetch(cancelled=True)
                return
            if (not self.prefetch_abort_sent and not self.pending_page_cache and not self.pending_frames
                    and self.expected_frame_ack is None and len(parts) == 5
                    and parts[:4] == [b"DREAMPAD/1", b"PAGE_OK", nonce, transfer]
                    and parts[4] == str(self.pending_transfer[1]).encode("ascii")):
                self._finish_prefetch(cancelled=self.prefetch_cancel_requested)
                return
        super().handle_line(line)

    def _finish_prefetch(self, *, cancelled):
        self.capabilities_at = time.monotonic()
        self.pending_transfer = None
        self.pending_frames.clear()
        self.pending_page_cache = False
        self.expected_frame_ack = None
        self.expected_icon_reference = False
        self.flow_control = False
        self.transfer_deadline = 0
        self.page_transfer_started_ns = None
        self.page_cache_query_started_ns = None
        self.transfer_timer.stop()
        self.prefetch_active = False
        self.prefetch_abort_sent = False
        self.prefetch_cancel_requested = False
        self.prefetch_finished.emit(cancelled)
        if cancelled:
            self.priority_ready.emit()

    def close(self):
        self.prefetch_active = False
        self.prefetch_abort_sent = False
        self.prefetch_cancel_requested = False
        super().close()
