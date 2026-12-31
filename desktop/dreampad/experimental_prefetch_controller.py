from pathlib import Path

from PySide6.QtCore import QObject, Signal

from dreampad.app import MainWindow, display_page_key
from dreampad.preview import button_icon_reference
from dreampad.profiles import Button, Page, Profile, is_home_page
from .device_event_router import DeviceEventRouter
from .experimental_pin_probe import ExperimentalPinProbe
from .experimental_ranked_prefetch import ExperimentalRankedPrefetch
from .experimental_prepared_page import PreparedPage
from .experimental_usage_collector import ExperimentalUsageCollector
from .footer_event_dispatcher import FooterEventDispatcher
from .prefetch_scheduler import PrefetchPlan, PrefetchScheduler, adjacent_targets
from .revisioned_prefetch_probe import RevisionedPrefetchProbe


class ExperimentalPrefetchController(QObject):
    failed = Signal(str)

    def __init__(self, window: MainWindow, probe: RevisionedPrefetchProbe) -> None:
        super().__init__(window)
        if window.device_probe is not probe:
            raise ValueError("Window and prefetch controller require the same device")
        self.window = window
        self.probe = probe
        self.enabled = False
        self.local_navigation_pending = False
        self._revision = 0
        self._signature = None
        self._displayed = None
        self._profile: Profile | None = None
        self._theme = None
        self._last_error = ""
        self._manual_send_pending = False
        self.ranked: ExperimentalRankedPrefetch | None = None
        self._last_capabilities = probe.capabilities
        self.scheduler = PrefetchScheduler(probe, self._is_current, self)
        self.scheduler.failed.connect(self._scheduler_failed)
        self.events = DeviceEventRouter(window, probe, self.scheduler, self)
        self.footer_events = FooterEventDispatcher(probe, self.scheduler, window.on_footer_navigation_requested, self)
        self.events.rejected.connect(self.failed.emit)
        self.footer_events.rejected.connect(self.failed.emit)
        probe.footer_revision_rejected.connect(self.failed.emit)
        probe.capabilities_changed.connect(self._capabilities_changed)
        probe.bind_footer_configuration(lambda: window.footer_navigation)
        window.sync_footer_navigation()
        window.timer.timeout.connect(self.refresh)
        probe.page_sent.connect(self._page_sent)
        window.send_page_button.clicked.disconnect(window.send_selected_page)
        window.send_page_button.clicked.connect(self._send_selected)

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        if not enabled:
            self.local_navigation_pending = False
            if self.ranked is not None:
                self.ranked.reset()
            self._signature = None
            self.scheduler.update_plan(None)
        else:
            self.refresh()

    def close(self) -> None:
        self.set_enabled(False)
        if self.ranked is not None:
            self.ranked.close()
        self.probe.capabilities_changed.disconnect(self._capabilities_changed)
        self.probe.page_sent.disconnect(self._page_sent)
        self.window.timer.timeout.disconnect(self.refresh)
        self.events.detach()
        self.footer_events.detach()
        self.window.send_page_button.clicked.disconnect(self._send_selected)
        self.window.send_page_button.clicked.connect(self.window.send_selected_page)

    def suspend_for_local_navigation(self) -> bool:
        if self.local_navigation_pending:
            return True
        if self.scheduler.priority is not None or self.scheduler.events:
            return False
        self.local_navigation_pending = True
        if self.ranked is not None:
            self.ranked.reset()
        self._signature = None
        self.scheduler.update_plan(None)
        return True

    def resume_after_local_navigation(self) -> None:
        if not self.local_navigation_pending:
            return
        self.local_navigation_pending = False
        self._signature = None
        self.refresh()

    def enable_usage_ranking(self, collector: ExperimentalUsageCollector) -> None:
        if self.ranked is not None:
            raise RuntimeError("Usage-based cache selection is already configured")
        if not isinstance(self.probe, ExperimentalPinProbe):
            raise ValueError("Usage-based cache selection requires the experimental pin probe")
        self.ranked = ExperimentalRankedPrefetch(self, self.probe, collector)
        self.refresh()

    def prepared_page_for(
        self, page: Page, index: int, count: int, buttons: tuple[Button, ...], *, home: bool = False,
    ) -> PreparedPage | None:
        ranked = self.ranked
        displayed = self.window._displayed_page
        request = ranked.request if ranked is not None else None
        if (not self.enabled or displayed is None or request is None
                or request.displayed != displayed or request.theme != self.probe.device_theme
                or request.capabilities != self.probe.capabilities):
            return None
        target = next((
            item for item in ranked.route_targets
            if item.page == page and item.index == index and item.count == count
            and item.buttons == buttons and item.home == home and item.prepared is not None
        ), None)
        if target is None:
            return None
        try:
            stamps = self._icon_stamps((target,))
        except (OSError, ValueError):
            return None
        if any(stamp not in request.stamps for stamp in stamps):
            return None
        return target.prepared

    def _send_selected(self) -> None:
        if self.probe.prefetch_active:
            self._manual_send_pending = True

            def send() -> None:
                self._manual_send_pending = False
                self.window.send_selected_page()

            self.scheduler.request_priority(send)
        else:
            self.window.send_selected_page()

    def _scheduler_failed(self, message: str) -> None:
        if self.scheduler.priority is None:
            self._manual_send_pending = False
        self.failed.emit(message)

    def _capabilities_changed(self, capabilities: frozenset[str]) -> None:
        if capabilities != self._last_capabilities:
            self._signature = None
            self._last_capabilities = capabilities

    def _page_sent(self, _message: str) -> None:
        self.refresh()

    def _is_current(self, plan: PrefetchPlan) -> bool:
        window = self.window
        displayed = window._displayed_page
        return (
            self.enabled and displayed == self._displayed and displayed is not None
            and displayed[0] == plan.displayed_transfer
            and self._profile is not None and self._profile in window.profiles
            and self.probe.device_theme == self._theme
            and window._profile_menu_snapshot is None and window._page_menu_snapshot is None
        )

    def _icon_stamps(self, targets) -> tuple[tuple[str, int, int], ...]:
        stamps = []
        for target in targets:
            present = set(target.page.slots)
            for button in target.buttons:
                if button.id not in present:
                    continue
                reference, _ = button_icon_reference(button)
                if not reference or reference.startswith("dreampad:"):
                    continue
                if reference.replace("/", "\\").startswith("\\\\") or "://" in reference:
                    raise ValueError("Network icon paths are not supported")
                path = Path(reference)
                if not path.is_absolute():
                    path = self.probe.icon_base / path
                info = path.stat()
                stamps.append((str(path), info.st_mtime_ns, info.st_size))
        return tuple(stamps)

    def refresh(self) -> None:
        if not self.enabled:
            return
        capability_error = "Prefetch cannot run: required device capabilities are unavailable"
        if not self.probe.required_prefetch_capabilities().issubset(self.probe.capabilities):
            if self.ranked is not None:
                self.ranked.reset()
            self._signature = None
            self.scheduler.update_plan(None)
            if self.probe.capabilities and capability_error != self._last_error:
                self._last_error = capability_error
                self.failed.emit(capability_error)
            return
        if self._last_error == capability_error:
            self._last_error = ""
        if (self.local_navigation_pending
                or getattr(self.probe, "local_navigation_active", False)):
            if self.ranked is not None:
                self.ranked.reset()
            self._signature = None
            self.scheduler.update_plan(None)
            return
        if self._manual_send_pending or self.scheduler.events:
            return
        window = self.window
        displayed = window._displayed_page
        if (not self.probe.port.isOpen() or not self.probe.connected or displayed is None
                or window._profile_menu_snapshot is not None or window._page_menu_snapshot is not None):
            if self.ranked is not None:
                self.ranked.reset()
            self._signature = None
            self.scheduler.update_plan(None)
            return
        foreground = window.foreground_profile
        if (self.probe.prefetch_active and window.auto_send_profile.isChecked()
                and window._navigation_override is None and foreground is not None
                and foreground.enabled and foreground.auto_switch
                and display_page_key(foreground, foreground.selected_page_index) != displayed[1]):
            self._signature = None
            self.scheduler.request_priority(lambda: window.maybe_auto_send_foreground_profile())
            return
        row = window.list.currentRow()
        if (self.probe.prefetch_active and not window.auto_send_profile.isChecked()
                and window._navigation_override is None and window.send_page_button.isEnabled()
                and 0 <= row < len(window.profiles)):
            selected = window.profiles[row]
            key = display_page_key(selected, selected.selected_page_index)
            if selected.enabled and key != displayed[1] and key != window._manual_failed_page_key:
                self._signature = None
                self.scheduler.request_priority(lambda: window.maybe_send_manual_profile())
                return
        profile = next((item for item in window.profiles if item.id == displayed[1][0]), None)
        index = displayed[1][1]
        if (profile is None or not profile.enabled or index >= len(profile.pages)
                or len(profile.pages) != displayed[2] or display_page_key(profile, index) != displayed[1]):
            if self.ranked is not None:
                self.ranked.reset()
            self._signature = None
            self.scheduler.update_plan(None)
            return
        if (self.ranked is not None and "cache-pin-v1" in self.probe.capabilities
                and self.probe.required_prefetch_capabilities().issubset(self.probe.capabilities)):
            self.ranked.refresh(profile, index, displayed)
            return
        if self.ranked is not None:
            self.ranked.reset()
        try:
            targets = adjacent_targets(
                profile.pages, index, lambda i: window.device_page_buttons(profile, i),
                lambda i: is_home_page(profile, i),
            )
            signature = (displayed, profile, self.probe.device_theme, targets, self._icon_stamps(targets))
        except (OSError, ValueError) as exc:
            self._signature = None
            self.scheduler.update_plan(None)
            message = f"Cannot prepare adjacent pages for prefetch: {exc}"
            if message != self._last_error:
                self.failed.emit(message)
                self._last_error = message
            return
        self._last_error = ""
        if signature == self._signature:
            return
        self._signature = signature
        self._displayed = displayed
        self._profile = profile
        self._theme = self.probe.device_theme
        self._revision += 1
        self.scheduler.update_plan(PrefetchPlan(displayed[0], self._revision, targets))
