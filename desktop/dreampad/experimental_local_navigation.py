"""Opt-in local navigation coordination for the isolated profile-copy experiment."""

import time
from dataclasses import replace
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Signal

from dreampad.adaptive_cache import PageRef, home_targets, select_pages
from dreampad.app import display_page_key
from .experimental_adaptive_targets import footer_targets
from .experimental_local_activation import ActivationBinding, ExperimentalLocalActivation, activation_binding


class ExperimentalLocalNavigation(QObject):
    failed = Signal(str)

    def __init__(self, snapshot, probe, tracker, collector) -> None:
        super().__init__(snapshot)
        self.snapshot = snapshot
        self.probe = probe
        self.tracker = tracker
        self.collector = collector
        self.window = snapshot.prefetch.window
        self.published = None
        self.prefetch_suspended = False
        self.state = "idle"
        self.closed = False
        self.next_attempt = 0.0
        self.plan_pending = None
        self.plan_applied = None
        self.plan_retry_at = 0.0
        self.last_plan_sent = None
        self.activation = ExperimentalLocalActivation(
            collector, lambda: probe.session_nonce, self._is_current,
            lambda page, index, transfer: self.window.apply_local_page(
                page.profile_id, page.page_id, index, transfer
            ),
            self,
        )
        self.activation.acknowledgement.connect(self._write_ack)
        self.activation.failed.connect(self._fail)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh)
        self.control_timer = QTimer(self)
        self.control_timer.setSingleShot(True)
        self.control_timer.timeout.connect(lambda: self._fail("Local navigation control timed out"))
        self.reconnect_timer = QTimer(self)
        self.reconnect_timer.setSingleShot(True)
        self.reconnect_timer.timeout.connect(self._resume_auto_reconnect)
        self.plan_timer = QTimer(self)
        self.plan_timer.setSingleShot(True)
        self.plan_timer.timeout.connect(self._plan_timeout)
        probe.local_frame.connect(self._frame)
        probe.page_sent.connect(self._page_sent)
        probe.capabilities_changed.connect(self._capabilities_changed)
        snapshot.invalidated.connect(self._invalidated)
        snapshot.synchronized.connect(lambda _generation: self.refresh())
        self.timer.start()

    def _is_current(self, binding: ActivationBinding) -> bool:
        probe, window = self.probe, self.window
        published = self.published
        displayed = window._displayed_page
        if (self.closed or published is None or self.snapshot.published != published
                or binding.revision != published.revision or binding.generation != published.generation
                or not self.snapshot.enabled or not probe.connected or not probe.port.isOpen()
                or not {"snapshot-sync-v2", "local-page-v2"}.issubset(probe.capabilities)
                or probe.session_nonce is None or probe.pending_transfer is not None
                or window._pending_display_page is not None or displayed is None
                or displayed[1][0] != binding.profile_id):
            return False
        profile = next((item for item in window.profiles if item.id == binding.profile_id), None)
        index = displayed[1][1]
        if (profile is None or not profile.enabled or len(profile.pages) != len(binding.pages)
                or not 0 <= index < len(profile.pages) or profile.pages[index].id != binding.pages[index]
                or displayed[1] != display_page_key(profile, index)):
            return False
        if (window.auto_send_profile.isChecked() and window.foreground_profile is not None
                and window.foreground_profile.id != profile.id
                and (window._navigation_override is None or window._navigation_override[0] != profile.id)):
            return False
        try:
            return self.snapshot._inputs() == published.request
        except (OSError, ValueError) as exc:
            self.failed.emit(f"Cannot verify local snapshot: {exc}")
            return False

    def _ready(self) -> bool:
        probe = self.probe
        published = self.snapshot.published
        displayed = self.window._displayed_page
        return (
            published is not None and displayed is not None and self.snapshot.enabled
            and any(ref.profile_id == displayed[1][0] for ref, _ in published.request.targets)
            and probe.connected and probe.port.isOpen() and probe.session_nonce is not None
            and {"snapshot-sync-v2", "local-page-v2"}.issubset(probe.capabilities)
            and not probe.snapshot_active and not probe.pin_active and not probe.prefetch_active
            and probe.prefetch_ready() and probe.pending is None and probe.pending_transfer is None
            and probe.pending_footer_transfer is None and probe.awaiting_footer_state is None
            and probe.pending_display_brightness is None and probe.pending_page_display is None
            and self.window._pending_display_page is None
        )

    def _should_suspend_prefetch(self) -> bool:
        published = self.snapshot.published
        displayed = self.window._displayed_page
        probe = self.probe
        if (published is None or displayed is None or not self.snapshot.enabled
                or not probe.connected or not probe.port.isOpen() or probe.snapshot_active
                or not any(ref.profile_id == displayed[1][0] for ref, _ in published.request.targets)):
            return False
        try:
            current = self.snapshot._inputs()
        except (OSError, ValueError):
            return False
        if not probe.capabilities:
            current = replace(current, capabilities=published.request.capabilities)
        return current == published.request

    def _suspend_prefetch(self) -> bool:
        suspend = getattr(self.snapshot.prefetch, "suspend_for_local_navigation", None)
        if suspend is None or not suspend():
            return False
        self.prefetch_suspended = True
        return True

    def _resume_prefetch(self) -> None:
        if not self.prefetch_suspended:
            return
        self.prefetch_suspended = False
        resume = getattr(self.snapshot.prefetch, "resume_after_local_navigation", None)
        if resume is not None:
            resume()

    def refresh(self) -> None:
        if self.closed:
            return
        if self.state in ("arming", "active"):
            binding = self.activation.binding
            if binding is None or not self._is_current(binding):
                self._invalidated()
            elif self.state == "active":
                self._refresh_plan(binding)
            return
        if self.state != "idle":
            return
        if self._should_suspend_prefetch():
            self._suspend_prefetch()
        else:
            self._resume_prefetch()
        if time.monotonic() < self.next_attempt or not self._ready():
            return
        published = self.snapshot.published
        displayed = self.window._displayed_page
        assert published is not None and displayed is not None
        self.published = published
        try:
            binding = activation_binding(published.request, uuid4().hex, published.revision,
                                         published.generation, displayed[1][0])
            if not self._is_current(binding):
                self.published = None
                return
            self.tracker.pause()
            try:
                self.activation.arm(binding)
            except (RuntimeError, ValueError):
                self.tracker.resume()
                raise
        except (RuntimeError, ValueError) as exc:
            self.published = None
            self.next_attempt = time.monotonic() + 5.0
            self.failed.emit(f"Cannot enable local navigation: {exc}")
            return
        nonce = self.probe.session_nonce
        frame = (f"DREAMPAD/1 LOCAL_ARM {nonce} {binding.session} {binding.revision} "
                 f"{binding.generation} {binding.profile_ordinal} {len(binding.pages)} "
                 f"{binding.profile_id.encode('utf-8').hex()} {displayed[0]}\n").encode("ascii")
        self._control("arming", frame)

    def _control(self, state: str, frame: bytes) -> None:
        self.state = state
        self.probe.local_control_active = True
        self.control_timer.start(3000)
        if self.probe.port.write(frame) != len(frame):
            self._fail(f"Cannot send local navigation control: {self.probe.port.errorString()}")

    def _page_sent(self, _message: str) -> None:
        if not self.closed and self.state in ("active", "arming"):
            self._invalidated()

    def _invalidated(self) -> None:
        if self.closed:
            return
        if self.state == "idle":
            self._resume_prefetch()
            return
        if self.state == "arming":
            self._fail("Local authorization was interrupted by a page or snapshot change")
            return
        if self.state != "active":
            return
        self._reset_plan()
        binding, nonce = self.activation.binding, self.probe.session_nonce
        if (binding is None or nonce is None or self.probe.pending is not None
                or (self.activation.last_event is not None
                    and self.activation.confirmed_sequence < self.activation.last_event.sequence)):
            self._fail("Local navigation could not be safely suspended")
            return
        self._control("disarming", f"DREAMPAD/1 LOCAL_DISARM {nonce} {binding.session}\n".encode("ascii"))

    def _frame(self, line: bytes) -> None:
        if self.closed:
            return
        fields = line.split(b" ")
        if len(fields) >= 2 and fields[1] in (b"LOCAL_PLAN_OK", b"LOCAL_PLAN_BUSY", b"LOCAL_PLAN_ERROR"):
            self._plan_reply(fields)
            return
        if len(fields) >= 2 and fields[1] == b"LOCAL_PAGE":
            if self.state != "active":
                self._fail("Unexpected local activation during a control transaction")
            else:
                self.activation.accept(line)
            return
        if self.state not in ("arming", "disarming"):
            return
        binding, nonce = self.activation.binding, self.probe.session_nonce
        if (len(fields) != 4 or binding is None or nonce is None
                or fields[2] != nonce.encode("ascii") or fields[3] != binding.session.encode("ascii")):
            return
        expected = b"LOCAL_ARM_OK" if self.state == "arming" else b"LOCAL_DISARM_OK"
        if fields[1] != expected:
            self._fail(f"Device rejected local navigation control: {fields[1].decode('ascii', errors='replace')}")
            return
        self.control_timer.stop()
        self.probe.local_control_active = False
        if self.state == "arming":
            self.state = "active"
            self.probe.local_navigation_active = True
            if not self._is_current(binding):
                self._invalidated()
        else:
            self._reset()

    def _write_ack(self, frame: bytes) -> None:
        if self.closed:
            return
        if self.state != "active" or self.probe.port.write(frame) != len(frame):
            self._fail("Cannot send local activation acknowledgement")

    def _capabilities_changed(self, _capabilities) -> None:
        if self.closed:
            return
        if not self.probe.connected or not self.probe.port.isOpen():
            self._reset()
        elif self.state in ("arming", "active"):
            binding = self.activation.binding
            if binding is None or not self._is_current(binding):
                self._invalidated()

    def _reset(self, *, resume_tracker: bool = True) -> None:
        self.control_timer.stop()
        self.probe.local_control_active = False
        self.probe.local_navigation_active = False
        self._reset_plan()
        self.activation.disarm()
        self.published = None
        self.state = "idle"
        self._resume_prefetch()
        if resume_tracker:
            self.tracker.resume()

    def _plan_targets(self, binding: ActivationBinding) -> tuple[tuple[int, int], ...]:
        if not self.snapshot.prefetch.enabled:
            return ()
        published = self.published
        displayed = self.window._displayed_page
        if published is None or displayed is None:
            raise ValueError("No current snapshot or displayed page")
        indexed = dict(published.request.targets)
        if len(indexed) != len(published.request.targets):
            raise ValueError("Duplicate page identifiers in published snapshot")
        profiles = sorted({ref.profile_id for ref in indexed}, key=lambda value: value.encode("utf-8"))
        ordinals = {profile: index for index, profile in enumerate(profiles)}
        current = PageRef(binding.profile_id, binding.pages[displayed[1][1]])
        configured_home = PageRef(*self.window.home_target) if self.window.home_target is not None else None
        home, right = home_targets(self.window.profiles, configured_home)
        selected = select_pages(
            indexed, current=current, home=home, home_right=right,
            footer=footer_targets(self.window.profiles, self.window.footer_navigation),
            active_profile=binding.profile_id, page_usage=self.collector.page_usage,
            profile_usage=self.collector.profile_usage, now=time.time(),
        )
        return tuple((ordinals[ref.profile_id], indexed[ref].index) for ref in selected)

    def _refresh_plan(self, binding: ActivationBinding) -> None:
        probe, window = self.probe, self.window
        if "local-prefetch-v1" not in probe.capabilities or time.monotonic() < self.plan_retry_at:
            return
        if (self.activation.last_event is not None
                and self.activation.confirmed_sequence < self.activation.last_event.sequence):
            return
        if (probe.session_nonce is None or probe.pending is not None or probe.pending_transfer is not None
                or probe.snapshot_active or probe.pin_active or probe.prefetch_active
                or not probe.prefetch_ready() or probe.pending_footer_transfer is not None
                or probe.awaiting_footer_state is not None or probe.pending_display_brightness is not None
                or probe.pending_page_display is not None
                or window._pending_display_page is not None or window._displayed_page is None):
            return
        try:
            targets = self._plan_targets(binding)
        except (IndexError, KeyError, TypeError, ValueError) as exc:
            self.plan_retry_at = time.monotonic() + 5.0
            self.failed.emit(f"Cannot prepare local prefetch plan: {exc}")
            return
        displayed = window._displayed_page[0]
        signature = (binding.session, binding.revision, binding.generation, displayed, targets)
        if self.plan_pending is not None:
            if self.plan_pending[3] == signature:
                return
            self.plan_timer.stop()
            self.plan_pending = None
        if signature == self.plan_applied:
            return
        if (targets and self.plan_applied is not None and signature[:4] == self.plan_applied[:4]
                and self.last_plan_sent is not None and time.monotonic() - self.last_plan_sent < 5.0):
            return
        plan_id, nonce = uuid4().hex, probe.session_nonce
        items = "".join(f" {profile}:{index}" for profile, index in targets)
        frame = (f"DREAMPAD/1 LOCAL_PLAN {nonce} {binding.session} {binding.revision} "
                 f"{binding.generation} {displayed} {plan_id} {len(targets)}{items}\n").encode("ascii")
        self.plan_pending = (plan_id, binding.session, nonce, signature)
        if probe.port.write(frame) != len(frame):
            self.plan_pending = None
            self.plan_retry_at = time.monotonic() + 5.0
            self.failed.emit(f"Cannot send local prefetch plan: {probe.port.errorString()}")
            return
        self.last_plan_sent = time.monotonic()
        self.plan_timer.start(3000)

    def _plan_reply(self, fields: list[bytes]) -> None:
        pending = self.plan_pending
        if (len(fields) != 5 or pending is None
                or fields[2:] != [pending[2].encode("ascii"), pending[1].encode("ascii"),
                                  pending[0].encode("ascii")]):
            return
        self.plan_timer.stop()
        self.plan_pending = None
        if fields[1] == b"LOCAL_PLAN_OK":
            self.plan_applied = pending[3]
        else:
            self.plan_retry_at = time.monotonic() + 1.0
            if fields[1] == b"LOCAL_PLAN_ERROR":
                self.failed.emit("Device rejected the local prefetch plan")

    def _plan_timeout(self) -> None:
        if self.plan_pending is not None:
            self.plan_pending = None
            self.plan_retry_at = time.monotonic() + 5.0
            self.failed.emit("Device did not acknowledge the local prefetch plan")

    def _reset_plan(self) -> None:
        self.plan_timer.stop()
        self.plan_pending = None
        self.plan_applied = None
        self.plan_retry_at = 0.0
        self.last_plan_sent = None

    def _fail(self, message: str) -> None:
        if self.closed:
            return
        self.failed.emit(message)
        self.next_attempt = time.monotonic() + 5.0
        if self.window.auto_usb_timer.isActive():
            self.window.auto_usb_timer.stop()
            self.reconnect_timer.start(16000)
        elif self.reconnect_timer.isActive():
            self.reconnect_timer.start(16000)
        self.probe.close()
        self._reset()

    def _resume_auto_reconnect(self) -> None:
        self.reconnect_timer.stop()
        if not self.closed:
            self.window.auto_usb_timer.start()

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.timer.stop()
        self.reconnect_timer.stop()
        if self.state != "idle":
            self.probe.close()
        self._reset(resume_tracker=False)
