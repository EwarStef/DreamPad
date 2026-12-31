import logging
import time
from collections import deque
from collections.abc import Callable
from uuid import uuid4

from PySide6.QtCore import Signal

from dreampad.device_probe import FooterButton
from dreampad.profiles import Button, Page
from .footer_revision_guard import FooterConfig, FooterRevisionGuard
from .prefetch_probe import PrefetchProbe


PREFETCH_CAPABILITIES = frozenset({
    "footer-nav-v1", "footer-state-v1", "footer-revision-v1", "footer-mode-v1", "page-v1",
    "grid-20-v1", "page-flow-v1", "icon-bulk-v1", "icon-cache-v2",
    "page-cache-v1", "page-prefetch-v1",
})

_navigation_log = logging.getLogger("dreampad.navigation_diagnostics")


class RevisionedPrefetchProbe(PrefetchProbe):
    committed_footer_requested = Signal(str, int)
    footer_revision_rejected = Signal(str)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.footer_guard: FooterRevisionGuard | None = None
        self._footer_config_source: Callable[[], FooterConfig] | None = None
        self._footer_started_transfer: str | None = None
        self.footer_mode_nonce: str | None = None
        self._pending_footer_mode: str | None = None
        self.footer_mode_deadline = 0.0
        self._mode_capability_reported = False
        self._queued_footer_presses: deque[tuple[str, str, str, int]] = deque()
        self.footer_revision_requested.connect(self._accept_footer_event)
        self.capabilities_changed.connect(self._check_footer_capabilities)
        self.prefetch_finished.connect(lambda _cancelled: self.sync_footer_navigation())

    def bind_footer_configuration(self, source: Callable[[], FooterConfig]) -> None:
        self._footer_config_source = source

    def set_footer_navigation(self, buttons: tuple[FooterButton, FooterButton]) -> None:
        if self._footer_config_source is None:
            super().set_footer_navigation(buttons)
        else:
            self.set_footer_configuration(self._footer_config_source(), buttons)

    def set_footer_configuration(
        self, config: FooterConfig, buttons: tuple[FooterButton, FooterButton],
    ) -> None:
        if self.footer_guard is None:
            self.footer_guard = FooterRevisionGuard(config)
            changed = True
        else:
            changed = self.footer_guard.desired != config or self.footer_buttons != buttons
            self.footer_guard.update(config)
            if changed:
                self.footer_guard.invalidate()
        if changed:
            self.synced_footer = None
            self.footer_cache_token = None
            if self._queued_footer_presses:
                self._queued_footer_presses.clear()
                self.footer_revision_rejected.emit("Queued footer requests cancelled after footer change")
        super().set_footer_navigation(buttons)
        if changed and self.prefetch_active:
            self.cancel_prefetch()

    def begin_prefetch(
        self, page: Page, index: int, count: int, buttons: tuple[Button, ...], *, home: bool = False,
    ) -> None:
        if not self.required_prefetch_capabilities().issubset(self.capabilities):
            raise RuntimeError("Prefetch requires revisioned footer and cache capabilities")
        if not self.prefetch_ready():
            raise RuntimeError("Prefetch requires a confirmed footer revision")
        super().begin_prefetch(page, index, count, buttons, home=home)

    def required_prefetch_capabilities(self) -> frozenset[str]:
        return PREFETCH_CAPABILITIES

    def prefetch_ready(self) -> bool:
        guard = self.footer_guard
        return (
            self.port.isOpen() and self.connected and self.session_nonce is not None
            and self.pending is None and self.awaiting_footer_state is None
            and self.footer_mode_nonce == self.session_nonce
            and guard is not None and guard.session is not None and guard.committed is not None
            and guard.accepts(guard.session, guard.committed.token)
        )

    def sync_footer_navigation(self) -> None:
        guard = self.footer_guard
        if ("footer-revision-v1" in self.capabilities
                and (guard is None or self.session_nonce is None
                     or self.footer_mode_nonce != self.session_nonce)):
            return
        if (guard is not None and "footer-revision-v1" in self.capabilities
                and self.port.isOpen() and self.connected):
            if guard.session is None:
                guard.connect(uuid4().hex)
            if guard.committed is None:
                self.synced_footer = None
        super().sync_footer_navigation()

    def send_next_footer_frame(self) -> None:
        guard = self.footer_guard
        transfer = self.pending_footer_transfer
        if (guard is not None and "footer-revision-v1" in self.capabilities
                and transfer is not None and transfer != self._footer_started_transfer):
            if guard.session is None:
                raise RuntimeError("Footer revision transfer started without a connection")
            guard.begin(transfer)
            self._footer_started_transfer = transfer
        super().send_next_footer_frame()

    def handle_line(self, line: bytes) -> None:
        parts = line.split(b" ")
        if parts[:2] in (
            [b"DREAMPAD/1", b"PAGE_REQUEST"], [b"DREAMPAD/1", b"FOOTER_PRESS"],
            [b"DREAMPAD/1", b"FOOTER_PRESS_V2"],
        ):
            _navigation_log.info("NAV stage=frame command=%s", parts[1].decode("ascii"))
        pong = self.pending is not None and line == f"DREAMPAD/1 PONG {self.pending}".encode("ascii")
        caps = (
            self.awaiting_capabilities is not None and len(parts) >= 3
            and parts[:2] == [b"DREAMPAD/1", b"CAPS"]
            and parts[2] == self.awaiting_capabilities.encode("ascii")
        )
        if pong:
            self.footer_mode_nonce = None
            self._pending_footer_mode = None
            self.footer_mode_deadline = 0.0
        if parts[:2] == [b"DREAMPAD/1", b"FOOTER_MODE_OK"]:
            if (self._pending_footer_mode is not None and self.session_nonce == self._pending_footer_mode
                    and parts == [b"DREAMPAD/1", b"FOOTER_MODE_OK",
                                  self._pending_footer_mode.encode("ascii"), b"2"]):
                if time.monotonic() >= self.footer_mode_deadline:
                    self._expire_footer_mode()
                    return
                self.footer_mode_nonce = self._pending_footer_mode
                self._pending_footer_mode = None
                self.footer_mode_deadline = 0.0
                self.sync_footer_navigation()
                self._flush_footer_presses()
            return
        guard = self.footer_guard
        valid_state = (
            guard is not None and self.awaiting_footer_state is not None
            and self.session_nonce is not None and "footer-state-v1" in self.capabilities
            and len(parts) == 4 and parts[:2] == [b"DREAMPAD/1", b"FOOTER_STATE"]
            and parts[2] == self.session_nonce.encode("ascii")
            and parts[2] == self.awaiting_footer_state[0].encode("ascii")
        )
        if valid_state and (
            guard.committed is None or parts[3] != guard.committed.token.encode("ascii")
        ):
            guard.invalidate()
            self.footer_cache_token = None
        valid_ack = (
            guard is not None and guard.session is not None and self.session_nonce is not None
            and self.pending_footer_transfer is not None
            and len(parts) == 4 and parts[:2] == [b"DREAMPAD/1", b"FOOTER_OK"]
            and parts[2] == self.session_nonce.encode("ascii")
            and parts[3] == self.pending_footer_transfer.encode("ascii")
            and not self.pending_footer_frames and self.pending_footer_sequence is None
        )
        if valid_ack and "footer-revision-v1" in self.capabilities:
            guard.commit(guard.session, self.pending_footer_transfer)
        super().handle_line(line)
        if caps:
            self._request_footer_mode()
        if valid_state:
            self._flush_footer_presses()
        if valid_ack and guard is not None and guard.committed is None:
            self.synced_footer = None
            self.sync_footer_navigation()

    def _accept_footer_event(self, page: str, revision: str, slot: int) -> None:
        guard = self.footer_guard
        if (guard is None or guard.session is None or not guard.accepts(guard.session, revision)
                or "footer-mode-v1" not in self.capabilities):
            _navigation_log.info("NAV stage=footer_validation outcome=stale_revision slot=%d", slot)
            self.footer_revision_rejected.emit("Ignored stale or uncommitted footer revision")
            return
        if (self.pending is not None or self.awaiting_footer_state is not None
                or self.footer_mode_nonce != self.session_nonce):
            if len(self._queued_footer_presses) >= 32:
                _navigation_log.info("NAV stage=footer_validation outcome=queue_full slot=%d", slot)
                self.footer_revision_rejected.emit("Footer request queue is full; request ignored")
                return
            _navigation_log.info("NAV stage=footer_validation outcome=queued slot=%d", slot)
            self._queued_footer_presses.append((guard.session, page, revision, slot))
            return
        _navigation_log.info("NAV stage=footer_validation outcome=accepted slot=%d", slot)
        self.committed_footer_requested.emit(page, slot)

    def _flush_footer_presses(self) -> None:
        if (self.pending is not None or self.awaiting_footer_state is not None
                or self.session_nonce is None or self.footer_mode_nonce != self.session_nonce):
            return
        while self._queued_footer_presses:
            session, page, revision, slot = self._queued_footer_presses.popleft()
            guard = self.footer_guard
            if (self.port.isOpen() and self.connected and guard is not None
                    and guard.accepts(session, revision)):
                _navigation_log.info("NAV stage=footer_flush outcome=accepted slot=%d", slot)
                self.committed_footer_requested.emit(page, slot)
            else:
                _navigation_log.info("NAV stage=footer_flush outcome=stale slot=%d", slot)
                self.footer_revision_rejected.emit("Ignored stale or uncommitted footer revision")

    def _check_footer_capabilities(self, capabilities: frozenset[str]) -> None:
        missing_mode = "footer-revision-v1" in capabilities and "footer-mode-v1" not in capabilities
        if missing_mode and not self._mode_capability_reported:
            self.footer_revision_rejected.emit("Device does not support safe footer mode negotiation")
        self._mode_capability_reported = missing_mode
        if self.footer_guard is not None and not {
            "footer-nav-v1", "footer-state-v1", "footer-revision-v1", "footer-mode-v1",
        }.issubset(capabilities):
            self.footer_guard.invalidate()
            self.footer_cache_token = None
        if "footer-mode-v1" not in capabilities:
            if self._queued_footer_presses:
                self._queued_footer_presses.clear()
                self.footer_revision_rejected.emit("Queued footer requests cancelled after capability loss")
            self.footer_mode_nonce = None
            self._pending_footer_mode = None
            self.footer_mode_deadline = 0.0

    def _request_footer_mode(self) -> None:
        if (not self.port.isOpen() or not self.connected or self.session_nonce is None
                or not {"footer-nav-v1", "footer-state-v1", "footer-revision-v1",
                        "footer-mode-v1"}.issubset(self.capabilities)
                or self.footer_mode_nonce == self.session_nonce
                or self._pending_footer_mode is not None):
            return
        nonce = self.session_nonce
        frame = f"DREAMPAD/1 FOOTER_MODE {nonce} 2\n".encode("ascii")
        if self.port.write(frame) != len(frame):
            error = self.port.errorString()
            self.close()
            self.footer_revision_rejected.emit(f"Cannot negotiate revisioned footer mode: {error}")
            return
        self._pending_footer_mode = nonce
        self.footer_mode_deadline = time.monotonic() + 3

    def _expire_footer_mode(self) -> None:
        self._pending_footer_mode = None
        self.footer_mode_deadline = 0.0
        self._queued_footer_presses.clear()
        self.footer_revision_rejected.emit("Device did not acknowledge the revisioned footer mode")

    def poll(self) -> None:
        if self._pending_footer_mode is not None:
            if time.monotonic() < self.footer_mode_deadline:
                return
            self._expire_footer_mode()
        if (self.footer_guard is not None and self.awaiting_footer_state is not None
                and self.awaiting_footer_state[0] == self.session_nonce
                and "footer-state-v1" in self.capabilities
                and time.monotonic() >= self.awaiting_footer_state[1]):
            self.footer_guard.invalidate()
            self.footer_cache_token = None
        super().poll()
        self._flush_footer_presses()

    def close(self) -> None:
        if self._queued_footer_presses:
            self._queued_footer_presses.clear()
            self.footer_revision_rejected.emit("Queued footer requests cancelled on disconnect")
        if self.footer_guard is not None:
            self.footer_guard.disconnect()
        self._footer_started_transfer = None
        self.footer_mode_nonce = None
        self._pending_footer_mode = None
        self.footer_mode_deadline = 0.0
        super().close()
        self._mode_capability_reported = False
