import logging
from itertools import count
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal

from dreampad.app import MainWindow
from .prefetch_scheduler import PrefetchScheduler
from .revisioned_prefetch_probe import RevisionedPrefetchProbe

_navigation_log = logging.getLogger("dreampad.navigation_diagnostics")


class DeviceEventRouter(QObject):
    rejected = Signal(str)

    def __init__(
        self, window: MainWindow, probe: RevisionedPrefetchProbe,
        scheduler: PrefetchScheduler, parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        if window.device_probe is not probe or scheduler.probe is not probe:
            raise ValueError("Window, scheduler, and event router require the same device")
        self.probe = probe
        self.scheduler = scheduler
        self._event_ids = count(1)
        connections = (
            (probe.page_requested, window.on_device_page_requested),
            (probe.page_list_requested, window.on_page_list_requested),
            (probe.page_selected, window.on_device_page_selected),
            (probe.profile_list_requested, window.on_profile_list_requested),
            (probe.profile_requested, window.on_device_profile_requested),
            (probe.home_requested, window.on_device_home_requested),
            (probe.tile_pressed, window.on_device_tile_pressed),
            (probe.tile_long_pressed, window.on_device_tile_long_pressed),
            (probe.volume_requested, window.on_device_volume_requested),
            (probe.volume_mute_requested, window.on_device_mute_requested),
        )
        self._connections = []
        for signal, handler in connections:
            wrapper = self._wrap(handler)
            signal.disconnect(handler)
            signal.connect(wrapper)
            self._connections.append((signal, handler, wrapper))

    def _wrap(self, handler: Callable[..., None]) -> Callable[..., None]:
        def route(*args: object) -> None:
            probe = self.probe
            scheduler = self.scheduler
            page_request = handler.__name__ == "on_device_page_requested"
            event_id = next(self._event_ids) if page_request else 0
            if page_request:
                _navigation_log.info(
                    "NAV stage=page_received id=%d page_index=%d prefetch=%d queued=%d waiting=%d",
                    event_id, args[1], probe.prefetch_active, len(scheduler.events),
                    scheduler.waiting_for_foreground,
                )
            if not (probe.prefetch_active or scheduler.events or scheduler.waiting_for_foreground):
                if page_request:
                    _navigation_log.info("NAV stage=page_dispatch id=%d mode=direct", event_id)
                handler(*args)
                return
            nonce = probe.session_nonce

            def execute() -> None:
                if not probe.port.isOpen() or not probe.connected or probe.session_nonce != nonce:
                    if page_request:
                        _navigation_log.info("NAV stage=page_dispatch id=%d outcome=old_connection", event_id)
                    self.rejected.emit("Queued device request belongs to an old connection")
                    return
                if page_request:
                    _navigation_log.info("NAV stage=page_dispatch id=%d mode=queued", event_id)
                handler(*args)

            if page_request:
                _navigation_log.info("NAV stage=page_enqueue id=%d", event_id)
            scheduler.request_event(execute)

        return route

    def detach(self) -> None:
        for signal, handler, wrapper in self._connections:
            signal.disconnect(wrapper)
            signal.connect(handler)
        self._connections.clear()
