from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QObject, QTimer, Signal

from dreampad.adaptive_cache import PageRef
from dreampad.profiles import Button, Page
from .experimental_prepared_page import PreparedPage
from .prefetch_probe import PrefetchProbe


@dataclass(frozen=True)
class PrefetchTarget:
    page: Page
    index: int
    count: int
    buttons: tuple[Button, ...]
    home: bool = False
    prepared: PreparedPage | None = None
    reference: PageRef | None = None


@dataclass(frozen=True)
class PrefetchPlan:
    displayed_transfer: str
    revision: int
    targets: tuple[PrefetchTarget, ...]


def adjacent_targets(
    pages: tuple[Page, ...],
    current: int,
    buttons_for_page: Callable[[int], tuple[Button, ...]],
    is_home: Callable[[int], bool],
) -> tuple[PrefetchTarget, ...]:
    if not 0 <= current < len(pages):
        raise ValueError("Current page is outside the profile")
    return tuple(
        PrefetchTarget(pages[index], index, len(pages), buttons_for_page(index), is_home(index))
        for index in (current + 1, current - 1) if 0 <= index < len(pages)
    )


class PrefetchScheduler(QObject):
    failed = Signal(str)

    def __init__(
        self, probe: PrefetchProbe, is_current: Callable[[PrefetchPlan], bool], parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self.probe = probe
        self.is_current = is_current
        self.plan: PrefetchPlan | None = None
        self.remaining: list[PrefetchTarget] = []
        self.priority: Callable[[], None] | None = None
        self.events: deque[Callable[[], None]] = deque()
        self.draining_events = False
        self.waiting_for_foreground = False
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._pump)
        probe.prefetch_finished.connect(self._finished)
        probe.priority_ready.connect(self._priority_ready)
        probe.prefetch_failed.connect(self._failed)
        probe.capabilities_changed.connect(self._capabilities_changed)
        probe.page_sent.connect(self._page_finished)
        probe.page_send_error.connect(self._page_failed)

    def update_plan(self, plan: PrefetchPlan | None) -> None:
        if plan == self.plan:
            return
        self.plan = plan
        self.remaining = list(plan.targets) if plan is not None else []
        self.timer.stop()
        if self.probe.prefetch_active:
            self.probe.cancel_prefetch()
        elif self.priority is None and self.remaining:
            self.timer.start()

    def request_priority(self, action: Callable[[], None]) -> None:
        self.plan = None
        self.remaining.clear()
        self.timer.stop()
        if self.probe.prefetch_active:
            self.priority = action
            self.probe.cancel_prefetch()
        elif self.probe.pending_transfer is not None:
            self.priority = action
            self.waiting_for_foreground = True
        else:
            self.priority = None
            action()

    def request_event(self, action: Callable[[], None]) -> None:
        if not self.probe.port.isOpen() or not self.probe.connected:
            self.failed.emit("Device disconnected before request could run")
            return
        if len(self.events) >= 32:
            self.failed.emit("Device request queue is full; request ignored")
            return
        self.events.append(action)
        self.plan = None
        self.remaining.clear()
        self.timer.stop()
        if self.probe.prefetch_active:
            self.probe.cancel_prefetch()
        elif self.priority is None:
            self._drain_events()

    def _drain_events(self) -> None:
        if self.draining_events or self.probe.prefetch_active or self.priority is not None:
            return
        self.draining_events = True
        try:
            while self.events and self.probe.port.isOpen() and self.probe.connected:
                if self.probe.pending_transfer is not None:
                    self.waiting_for_foreground = True
                    return
                self.waiting_for_foreground = False
                self.events.popleft()()
        finally:
            self.draining_events = False
        if not self.events and self.plan is not None and self.remaining:
            self.timer.start()

    def _page_finished(self, _message: str) -> None:
        self.waiting_for_foreground = False
        if self.priority is not None:
            self._priority_ready()
        else:
            self._drain_events()

    def _page_failed(self, message: str) -> None:
        if self.waiting_for_foreground or (self.draining_events and self.events):
            self.waiting_for_foreground = False
            self.events.clear()
            self.priority = None
            self.failed.emit(f"Device page transfer failed before queued requests could run: {message}")

    def _pump(self) -> None:
        probe = self.probe
        if self.events or self.priority is not None:
            return
        if not self.plan or not self.remaining:
            if self.plan and self.probe.prefetch_active and not self.is_current(self.plan):
                self.update_plan(None)
            elif not self.probe.prefetch_active:
                self.timer.stop()
            return
        if not self.is_current(self.plan):
            self.update_plan(None)
            return
        if not probe.port.isOpen() or not probe.connected or not probe.session_nonce:
            self.update_plan(None)
            return
        if "page-prefetch-v1" not in probe.capabilities:
            self.update_plan(None)
            return
        if not probe.required_prefetch_capabilities().issubset(probe.capabilities):
            self._failed("Prefetch cannot run: required device capabilities are unavailable")
            return
        if (probe.prefetch_active or probe.pending is not None or probe.pending_transfer is not None
                or probe.pending_footer_transfer is not None or probe.awaiting_footer_state is not None
                or probe.pending_page_display is not None or probe.pending_display_brightness is not None):
            return
        if not probe.prefetch_ready():
            return
        target = self.remaining.pop(0)
        self.timer.stop()
        try:
            if target.prepared is None:
                probe.begin_prefetch(target.page, target.index, target.count, target.buttons, home=target.home)
            else:
                from .experimental_pin_probe import ExperimentalPinProbe
                if not isinstance(probe, ExperimentalPinProbe):
                    raise RuntimeError("Prepared prefetch requires the experimental pin probe")
                probe.begin_prepared_prefetch(
                    target.page, target.index, target.count, target.buttons, target.prepared, home=target.home,
                )
            if self.plan is not None and probe.prefetch_active:
                self.timer.start()
        except RuntimeError as exc:
            if self.plan is not None:
                self._failed(str(exc))

    def _finished(self, cancelled: bool) -> None:
        if not cancelled and self.priority is None and self.remaining:
            self.timer.start()
        else:
            self.timer.stop()

    def _priority_ready(self) -> None:
        action, self.priority = self.priority, None
        if action is not None:
            self.plan = None
            self.remaining.clear()
            self.timer.stop()
            action()
        if self.events:
            self._drain_events()
        elif action is None and self.remaining:
            self.timer.start()

    def _failed(self, message: str) -> None:
        self.timer.stop()
        self.plan = None
        self.remaining.clear()
        self.priority = None
        self.events.clear()
        self.waiting_for_foreground = False
        self.failed.emit(message)

    def _capabilities_changed(self, capabilities: frozenset[str]) -> None:
        if not self.probe.connected or "page-prefetch-v1" not in capabilities:
            waiting = self.priority is not None
            queued = bool(self.events)
            staging = self.plan is not None
            self.timer.stop()
            self.plan = None
            self.remaining.clear()
            self.priority = None
            self.events.clear()
            self.waiting_for_foreground = False
            if queued:
                self.failed.emit("Device disconnected before queued requests could run")
            elif waiting:
                self.failed.emit("Device disconnected before the priority request could run")
            elif staging:
                self.failed.emit("Prefetch stopped because the device disconnected or no longer supports it")
