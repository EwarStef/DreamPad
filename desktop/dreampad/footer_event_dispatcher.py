import logging
from itertools import count
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal

from .prefetch_scheduler import PrefetchScheduler
from .revisioned_prefetch_probe import RevisionedPrefetchProbe

_navigation_log = logging.getLogger("dreampad.navigation_diagnostics")


class FooterEventDispatcher(QObject):
    rejected = Signal(str)

    def __init__(
        self, probe: RevisionedPrefetchProbe, scheduler: PrefetchScheduler,
        dispatch: Callable[[str, int], None], parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        if scheduler.probe is not probe:
            raise ValueError("Scheduler and footer dispatcher require the same device")
        self.probe = probe
        self.scheduler = scheduler
        self.dispatch = dispatch
        self._event_ids = count(1)
        probe.committed_footer_requested.disconnect(dispatch)
        probe.committed_footer_requested.connect(self._enqueue)

    def detach(self) -> None:
        self.probe.committed_footer_requested.disconnect(self._enqueue)
        self.probe.committed_footer_requested.connect(self.dispatch)

    def _enqueue(self, page: str, slot: int) -> None:
        event_id = next(self._event_ids)
        _navigation_log.info(
            "NAV stage=footer_received id=%d slot=%d prefetch=%d queued=%d waiting=%d",
            event_id, slot, self.probe.prefetch_active, len(self.scheduler.events),
            self.scheduler.waiting_for_foreground,
        )
        guard = self.probe.footer_guard
        if guard is None or guard.committed is None or guard.session is None:
            _navigation_log.info("NAV stage=footer_dispatch id=%d outcome=uncommitted", event_id)
            self.rejected.emit("Footer revision is not committed")
            return
        session, revision, nonce = guard.session, guard.committed.token, self.probe.session_nonce

        def execute() -> None:
            probe = self.probe
            current = probe.footer_guard
            if (not probe.port.isOpen() or not probe.connected or nonce != probe.session_nonce
                    or probe.pending is not None or probe.awaiting_footer_state is not None
                    or current is None or not current.accepts(session, revision)):
                _navigation_log.info("NAV stage=footer_dispatch id=%d outcome=stale", event_id)
                self.rejected.emit("Queued footer request became stale")
                return
            _navigation_log.info("NAV stage=footer_dispatch id=%d outcome=execute", event_id)
            self.dispatch(page, slot)

        _navigation_log.info("NAV stage=footer_enqueue id=%d", event_id)
        self.scheduler.request_event(execute)
