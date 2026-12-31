"""Optional, cancellable pin transactions on the experimental USB probe."""

from collections.abc import Sequence
import logging
from pathlib import Path
import time
from uuid import uuid4

from PySide6.QtCore import QTimer, Signal

from dreampad.device_probe import FooterButton, page_cache_key
from dreampad.profiles import Button, Page
from .experimental_pin_transaction import PinTransaction
from .experimental_prepared_page import PageEncoding, PreparedPage
from .footer_revision_guard import FooterConfig
from .local_navigation_protocol import LocalNavigationSession, LocalPage, StaleTransport, parse_local_page
from .revisioned_prefetch_probe import RevisionedPrefetchProbe

_logger = logging.getLogger(__name__)


class ExperimentalPinProbe(RevisionedPrefetchProbe):
    pin_finished = Signal(bool)
    pin_failed = Signal(str)
    local_cache_page = Signal(bytes)
    local_cache_resync_ok = Signal(bytes)
    local_cache_disarm_reply = Signal(bytes)
    local_cache_arm_reply = Signal(bytes)
    local_cache_reject_reply = Signal(bytes)
    local_cache_error = Signal(str)
    local_cache_status = Signal(object)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._status_request: str | None = None
        self._status_reply: dict = {}
        self._pin_transaction: PinTransaction | None = None
        self._pin_revision = 0
        self._page_key_candidate: tuple[str, str] | None = None
        self._prepared_next: PreparedPage | None = None
        self._prepared_for_prefetch = False
        self.displayed_cache_binding: tuple[str, str] | None = None
        self._pin_timer = QTimer(self)
        self._pin_timer.setSingleShot(True)
        self._pin_timer.timeout.connect(self._pin_timeout)
        self.page_sent.connect(self._page_confirmed)
        self.capabilities_changed.connect(self._pin_capabilities_changed)

    @property
    def pin_active(self) -> bool:
        return self._pin_transaction is not None

    def _page_confirmed(self, _message: str) -> None:
        self.displayed_cache_binding = self._page_key_candidate
        self._page_key_candidate = None

    def _pin_capabilities_changed(self, capabilities: frozenset[str]) -> None:
        if "cache-pin-v1" not in capabilities:
            self.cancel_pin_update()

    def prefetch_ready(self) -> bool:
        return not self.pin_active and super().prefetch_ready()

    def begin_pin_update(
        self, displayed: str, keys: Sequence[str],
        routes: Sequence[tuple[str, str, str]] | None = None,
    ) -> None:
        if (self.pin_active or not self.port.isOpen() or not self.connected or self.session_nonce is None
                or "cache-pin-v1" not in self.capabilities or not super().prefetch_ready()
                or self.prefetch_active or self.pending_transfer is not None
                or self.pending_footer_transfer is not None or self.pending_display_brightness is not None
                or self.pending_page_display is not None):
            raise RuntimeError("Cache pinning is unavailable while the device is busy or unsupported")
        if (self.displayed_cache_binding is None or self.displayed_cache_binding[0] != displayed
                or self.displayed_cache_binding[1] not in keys):
            raise ValueError("Cache pinning requires the confirmed displayed page and its cache key")
        if self._pin_revision >= 0xFFFFFFFF:
            raise RuntimeError("Cache pin revision exhausted; reconnect the device")
        extended_routes = "cache-routes-v1" in self.capabilities
        if extended_routes or "page-prepare-v1" in self.capabilities:
            routes = () if routes is None else routes
        elif routes is not None:
            raise RuntimeError("The device does not support speculative page preparation")
        revision = self._pin_revision + 1
        transaction = PinTransaction(
            self.session_nonce, uuid4().hex, displayed, revision, keys, routes,
            source_key=self.displayed_cache_binding[1] if routes is not None else None,
            extended_routes=extended_routes,
        )
        self._pin_revision = revision
        self._pin_transaction = transaction
        self._send_pin_frame(transaction.first_frame)

    def _send_pin_frame(self, frame: bytes) -> None:
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self._finish_pin(f"Cannot send cache pins: {error}")
            self.close()
            return
        self._pin_timer.start(3000)

    def _finish_pin(self, error: str | None = None, *, cancelled: bool = False) -> None:
        transaction, self._pin_transaction = self._pin_transaction, None
        self._pin_timer.stop()
        if transaction is None:
            return
        transaction.cancel()
        if error is not None:
            self.pin_failed.emit(error)
        else:
            self.pin_finished.emit(cancelled)

    def cancel_pin_update(self) -> None:
        self._finish_pin(cancelled=True)

    def _pin_timeout(self) -> None:
        self._finish_pin("Device did not acknowledge the cache pin transaction")

    def acknowledge_local_cache(self, session: LocalNavigationSession, event: LocalPage) -> None:
        if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                or "local-cache-nav-v1" not in self.capabilities):
            raise RuntimeError("Cannot acknowledge local navigation on an unsupported or disconnected device")
        frame = session.acknowledgement(event, self.session_nonce)
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.close()
            raise OSError(f"Cannot acknowledge local navigation: {error}")

    def reject_local_cache(self, session: LocalNavigationSession, event: LocalPage) -> None:
        if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                or "local-cache-nav-v1" not in self.capabilities):
            raise RuntimeError("Cannot reject local navigation on an unsupported or disconnected device")
        frame = session.rejection(event, self.session_nonce)
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.close()
            raise OSError(f"Cannot reject local navigation: {error}")

    def acknowledge_local_resync(
        self, session: LocalNavigationSession, event: LocalPage, transfer: str, key: str,
    ) -> None:
        if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                or "local-cache-nav-v1" not in self.capabilities):
            raise RuntimeError("Cannot acknowledge local resynchronization on an unsupported or disconnected device")
        if self.displayed_cache_binding != (transfer, key):
            raise ValueError("Resynchronized page has not been confirmed by the device")
        frame = session.resync_acknowledgement(event, self.session_nonce, transfer, key)
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.close()
            raise OSError(f"Cannot acknowledge local resynchronization: {error}")

    def disarm_local_cache(self, session: LocalNavigationSession) -> None:
        if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                or "local-cache-nav-v1" not in self.capabilities):
            raise RuntimeError("Cannot disarm local navigation on an unsupported or disconnected device")
        frame = session.disarm_request(self.session_nonce)
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.close()
            raise OSError(f"Cannot disarm local navigation: {error}")

    def arm_local_cache(self, session: LocalNavigationSession) -> None:
        if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                or "local-cache-nav-v1" not in self.capabilities or self.pin_active
                or not super().prefetch_ready() or self.prefetch_active
                or self.pending_transfer is not None or self.pending_footer_transfer is not None
                or self.pending_display_brightness is not None or self.pending_page_display is not None):
            raise RuntimeError("Cannot arm local navigation on a busy or unsupported device")
        if self.displayed_cache_binding != (session.source_transfer, session.source_key):
            raise ValueError("Local navigation requires the confirmed displayed page")
        frame = session.arm_request(self.session_nonce)
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.close()
            raise OSError(f"Cannot arm local navigation: {error}")

    def request_local_cache_status(self) -> None:
        if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                or "local-cache-status-v1" not in self.capabilities):
            raise RuntimeError("Cannot read local navigation routes on an unsupported or disconnected device")
        request = uuid4().hex
        self._status_request = request
        self._status_reply = {}
        frame = f"DREAMPAD/1 LOCAL_CACHE_STATUS {self.session_nonce} {request}\n".encode("ascii")
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.close()
            raise OSError(f"Cannot read local navigation routes: {error}")

    def _handle_status_line(self, line: bytes) -> None:
        fields = line.decode("ascii", "replace").split(" ")
        if (len(fields) < 4 or self.session_nonce is None or fields[2] != self.session_nonce
                or fields[3] != self._status_request):
            _logger.info("Ignored an outdated local navigation status reply")
            return
        try:
            if fields[1] == "LOCAL_STATUS":
                state, cached, routes, page_index, page_count = fields[4:]
                self._status_reply.update(
                    state=state, cached_pages=int(cached), live_routes=int(routes),
                    page_index=int(page_index), page_count=int(page_count),
                )
            else:
                slot, key, page_index, actions = fields[4:]
                self._status_reply.setdefault("sets", {})[int(slot)] = (
                    None if key == "-" else key, int(page_index),
                    () if actions == "-" else tuple(actions.split(",")),
                )
        except ValueError:
            _logger.warning("Invalid local navigation status reply")
            return
        if "state" in self._status_reply and len(self._status_reply.get("sets", ())) == 2:
            reply, self._status_reply, self._status_request = self._status_reply, {}, None
            self.local_cache_status.emit(reply)

    def handle_line(self, line: bytes) -> None:
        if line.startswith((b"DREAMPAD/1 LOCAL_STATUS ", b"DREAMPAD/1 LOCAL_STATUS_ROUTES ")):
            self._handle_status_line(line)
            return
        if line.startswith(b"DREAMPAD/1 LOCAL_CACHE_REJECT_OK "):
            fields = line.split(b" ")
            if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                    or "local-cache-nav-v1" not in self.capabilities or len(fields) != 6):
                message = "Invalid or unsupported local rejection reply"
                _logger.warning(message)
                self.local_cache_error.emit(message)
            elif fields[2] == self.session_nonce.encode("ascii"):
                self.local_cache_reject_reply.emit(line)
            else:
                _logger.info("Ignored local rejection reply from an older transport nonce")
            return
        if line.startswith(b"DREAMPAD/1 LOCAL_CACHE_ARM_OK "):
            fields = line.split(b" ")
            if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                    or "local-cache-nav-v1" not in self.capabilities or len(fields) != 4):
                message = "Invalid or unsupported local arm reply"
                _logger.warning(message)
                self.local_cache_error.emit(message)
            elif fields[2] == self.session_nonce.encode("ascii"):
                self.local_cache_arm_reply.emit(line)
            else:
                _logger.info("Ignored local arm reply from an older transport nonce")
            return
        if line.startswith((b"DREAMPAD/1 LOCAL_CACHE_DISARM_OK ", b"DREAMPAD/1 LOCAL_CACHE_DISARM_BUSY ")):
            fields = line.split(b" ")
            if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                    or "local-cache-nav-v1" not in self.capabilities or len(fields) != 4):
                message = "Invalid or unsupported local disarm reply"
                _logger.warning(message)
                self.local_cache_error.emit(message)
            elif fields[2] == self.session_nonce.encode("ascii"):
                self.local_cache_disarm_reply.emit(line)
            else:
                _logger.info("Ignored local disarm reply from an older transport nonce")
            return
        if line.startswith(b"DREAMPAD/1 LOCAL_CACHE_RESYNC_OK "):
            fields = line.split(b" ")
            if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                    or "local-cache-nav-v1" not in self.capabilities or len(fields) != 7):
                message = "Invalid or unsupported local resynchronization confirmation"
                _logger.warning(message)
                self.local_cache_error.emit(message)
            elif fields[2] == self.session_nonce.encode("ascii"):
                self.local_cache_resync_ok.emit(line)
            else:
                _logger.info("Ignored local resynchronization confirmation from an older transport nonce")
            return
        if line.startswith(b"DREAMPAD/1 LOCAL_CACHE_PAGE "):
            if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                    or "local-cache-nav-v1" not in self.capabilities):
                message = "Local navigation event received without a supported connection"
                _logger.warning(message)
                self.local_cache_error.emit(message)
                return
            try:
                parse_local_page(line, self.session_nonce)
            except StaleTransport:
                _logger.info("Ignored local navigation event from an older transport nonce")
            except ValueError as exc:
                message = f"Invalid local navigation event: {exc}"
                _logger.warning(message)
                self.local_cache_error.emit(message)
            else:
                self.local_cache_page.emit(line)
            return
        transaction = self._pin_transaction
        if transaction is not None and line.startswith(b"DREAMPAD/1 CACHE_PIN_"):
            try:
                progress = transaction.accept(line)
            except (RuntimeError, ValueError) as exc:
                self._finish_pin(str(exc))
            else:
                if progress is not None:
                    self.capabilities_at = time.monotonic()
                    if progress.complete:
                        self._finish_pin()
                    elif progress.next_frame is not None:
                        self._send_pin_frame(progress.next_frame)
            return
        if transaction is not None:
            parts = line.split(b" ", 3)
            commands = {b"PAGE_REQUEST", b"FOOTER_PRESS", b"FOOTER_PRESS_V2"}
            extended_commands = set()
            if "cache-routes-v1" in self.capabilities:
                extended_commands = {
                    b"HOME_REQUEST", b"PAGE_SELECT", b"PROFILE_SELECT", b"TILE_PRESS", b"TILE_LONG",
                    b"PAGE_LIST_REQUEST", b"PROFILE_LIST_REQUEST",
                }
            if (len(parts) >= 2 and parts[0] == b"DREAMPAD/1"
                    and (parts[1] in commands or (len(parts) >= 3 and parts[1] in extended_commands
                                                  and parts[2] == transaction.nonce))):
                self.cancel_pin_update()
        super().handle_line(line)

    def send_page(
        self, page: Page, page_index: int, page_count: int, buttons: tuple[Button, ...], *, home: bool = False,
    ) -> None:
        self.cancel_pin_update()
        self._page_key_candidate = None
        super().send_page(page, page_index, page_count, buttons, home=home)

    def begin_prepared_prefetch(
        self, page: Page, index: int, count: int, buttons: tuple[Button, ...],
        prepared: PreparedPage, *, home: bool = False,
    ) -> None:
        if self._prepared_next is not None:
            raise RuntimeError("A prepared page transfer is already starting")
        self._prepared_next = prepared
        self._prepared_for_prefetch = True
        try:
            super().begin_prefetch(page, index, count, buttons, home=home)
        finally:
            self._prepared_next = None
            self._prepared_for_prefetch = False

    def send_prepared_page(
        self, page: Page, index: int, count: int, buttons: tuple[Button, ...],
        prepared: PreparedPage, *, home: bool = False,
    ) -> bool:
        capabilities = self.capabilities
        fast_icons = {"icon-bulk-v1", "page-flow-v1"}.issubset(capabilities)
        cache_icons = fast_icons and bool({"icon-cache-v1", "icon-cache-v2"} & capabilities)
        fast_reference = cache_icons and "icon-cache-v2" in capabilities
        if (self._prepared_next is not None or self.prefetch_active or self.pin_active
                or self.pending is not None or self.pending_transfer is not None
                or self.pending_footer_transfer is not None
                or not {"page-v1", "page-cache-v1"}.issubset(capabilities)
                or not (fast_icons and cache_icons and fast_reference)):
            return False
        encoding = PageEncoding(
            page, index, count, buttons, self.icon_base, fast_icons, cache_icons, fast_reference,
            "clock-v1" in capabilities, home,
            ("#0b112b" if self.device_theme == "dark" else "#f2f5ff")
            if "icon-background-v1" in capabilities else None,
        )
        if prepared.encoding != encoding:
            return False
        self._prepared_next = prepared
        try:
            self.send_page(page, index, count, buttons, home=home)
        finally:
            self._prepared_next = None
        _logger.info("DREAMPAD_PERF event=page_prepared_reuse page_index=%d", index)
        return True

    def _encode_page_frames(
        self, nonce: str, transfer_id: str, page_index: int, page_count: int,
        page: Page, buttons: tuple[Button, ...], *, icon_base: Path | None = None,
        fast_icons: bool = False, cache_icons: bool = False, fast_reference: bool = False,
        clock_supported: bool = False, home: bool = False, icon_background: str | None = None,
    ) -> list[bytes]:
        if self._prepared_next is not None:
            if (self.prefetch_active != self._prepared_for_prefetch
                    or not (fast_icons and cache_icons and fast_reference)):
                raise ValueError("Prepared page is incompatible with the active transfer")
            encoding = PageEncoding(page, page_index, page_count, buttons, icon_base, fast_icons,
                                    cache_icons, fast_reference, clock_supported, home, icon_background)
            if self._prepared_next.encoding != encoding:
                raise ValueError("Prepared page no longer matches the requested page or device settings")
            return self._prepared_next.bind(nonce, transfer_id)
        return super()._encode_page_frames(
            nonce, transfer_id, page_index, page_count, page, buttons, icon_base=icon_base,
            fast_icons=fast_icons, cache_icons=cache_icons, fast_reference=fast_reference,
            clock_supported=clock_supported, home=home, icon_background=icon_background,
        )

    def start_page_frames(self) -> None:
        if (self.pending_transfer is not None and self.session_nonce is not None
                and "page-cache-v1" in self.capabilities and self.flow_control and self.cache_icons):
            self._page_key_candidate = (self.pending_transfer[0], page_cache_key(self.pending_frames))
        else:
            self._page_key_candidate = None
        super().start_page_frames()

    def send_next_footer_frame(self) -> None:
        self.cancel_pin_update()
        super().send_next_footer_frame()

    def set_footer_configuration(
        self, config: FooterConfig, buttons: tuple[FooterButton, FooterButton],
    ) -> None:
        if self.footer_guard is None or self.footer_guard.desired != config or self.footer_buttons != buttons:
            self.cancel_pin_update()
        super().set_footer_configuration(config, buttons)

    def set_footer_navigation(self, buttons: tuple[FooterButton, FooterButton]) -> None:
        if self.footer_buttons != buttons:
            self.cancel_pin_update()
        super().set_footer_navigation(buttons)

    def poll(self) -> None:
        if not self.pin_active:
            super().poll()

    def close(self) -> None:
        self.cancel_pin_update()
        self._page_key_candidate = None
        self.displayed_cache_binding = None
        self._status_request = None
        self._status_reply = {}
        super().close()
