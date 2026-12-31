"""Ranked, non-blocking cache pinning for the isolated prefetch experiment."""

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
import logging
import time

from PySide6.QtCore import QObject, QTimer

from dreampad.adaptive_cache import PageRef
from dreampad.profiles import Profile
from .experimental_adaptive_targets import adaptive_targets, footer_targets, navigation_routes
from .experimental_pin_probe import ExperimentalPinProbe
from .experimental_prepared_page import prepare_page
from .experimental_usage_collector import ExperimentalUsageCollector
from .prefetch_scheduler import PrefetchPlan, PrefetchTarget

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Preparation:
    signature: tuple
    displayed: tuple
    profile: Profile
    theme: str
    current_key: str
    targets: tuple[PrefetchTarget, ...]
    stamps: tuple
    capabilities: frozenset[str]


def prepare_keys(
    request: Preparation, icon_base,
) -> tuple[tuple[str, ...], tuple[PrefetchTarget, ...], tuple[PrefetchTarget, ...]]:
    background = None
    if "icon-background-v1" in request.capabilities:
        background = "#0b112b" if request.theme == "dark" else "#f2f5ff"
    keys = [request.current_key]
    targets = []
    routes = []
    for target in request.targets:
        prepared = prepare_page(
            target.page, target.index, target.count, target.buttons, icon_base=icon_base,
            fast_icons=True, cache_icons=True, fast_reference=True,
            clock_supported="clock-v1" in request.capabilities,
            home=target.home, icon_background=background,
        )
        prepared_target = replace(target, prepared=prepared)
        routes.append(prepared_target)
        if prepared.key not in keys:
            keys.append(prepared.key)
            targets.append(prepared_target)
    return tuple(keys), tuple(targets), tuple(routes)


class ExperimentalRankedPrefetch(QObject):
    def __init__(self, controller, probe: ExperimentalPinProbe, collector: ExperimentalUsageCollector) -> None:
        super().__init__(controller)
        self.controller = controller
        self.probe = probe
        self.collector = collector
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dreampad-page-prepare")
        self.request: Preparation | None = None
        self.job: Future | None = None
        self.job_request: Preparation | None = None
        self.keys: tuple[str, ...] | None = None
        self.prepared_targets: tuple[PrefetchTarget, ...] = ()
        self.route_targets: tuple[PrefetchTarget, ...] = ()
        self.phase = "idle"
        self.closed = False
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._advance)
        probe.pin_finished.connect(self._pin_finished)
        probe.pin_failed.connect(self._pin_failed)
        collector.updated.connect(controller.refresh)

    def reset(self) -> None:
        self.timer.stop()
        self.request = None
        self.keys = None
        self.prepared_targets = ()
        self.route_targets = ()
        self.phase = "idle"
        self.probe.cancel_pin_update()

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.reset()
        self.collector.updated.disconnect(self.controller.refresh)
        self.probe.pin_finished.disconnect(self._pin_finished)
        self.probe.pin_failed.disconnect(self._pin_failed)
        self.executor.shutdown(wait=True, cancel_futures=True)

    def _pin_finished(self, cancelled: bool) -> None:
        if self.phase != "pinning":
            return
        self.phase = "ready" if cancelled else "pinned"
        self.timer.start()

    def _pin_failed(self, message: str) -> None:
        if self.phase == "pinning":
            self.phase = "failed"
            self.timer.stop()
            self.controller.failed.emit(message)

    def _advance(self) -> None:
        if (self.phase == "pinned" or (self.phase == "preparing" and self.job is not None and self.job.done())
                or (self.phase == "ready" and self._can_pin())):
            self.controller.refresh()

    def _can_pin(self) -> bool:
        probe = self.probe
        return (
            not probe.prefetch_active and probe.prefetch_ready() and probe.pending is None
            and probe.pending_transfer is None and probe.pending_footer_transfer is None
            and probe.awaiting_footer_state is None and probe.pending_display_brightness is None
            and probe.pending_page_display is None
        )

    def refresh(self, profile: Profile, index: int, displayed: tuple) -> None:
        if self.closed:
            return
        controller, window, probe = self.controller, self.controller.window, self.probe
        binding = probe.displayed_cache_binding
        if binding is None or binding[0] != displayed[0]:
            self.reset()
            controller.scheduler.update_plan(None)
            return
        try:
            home = PageRef(*window.home_target) if window.home_target is not None else None
            targets = adaptive_targets(
                window.profiles, current=PageRef(profile.id, profile.pages[index].id),
                configured_home=home, footer=footer_targets(window.profiles, window.footer_navigation),
                active_profile=profile.id, page_usage=self.collector.page_usage,
                profile_usage=self.collector.profile_usage, buttons_for_page=window.device_page_buttons,
                now=time.time(), include_tile_navigation="cache-routes-v1" in probe.capabilities,
                prioritize_footer="cache-routes-v1" in probe.capabilities,
            )
            stamps = controller._icon_stamps(targets)
            guard = probe.footer_guard
            footer_revision = (
                guard.committed.token
                if guard is not None and guard.committed is not None
                and guard.committed.config == window.footer_navigation else None
            )
            page_revision = (
                window.prepare_page_menu_revision(displayed[0], profile)
                if "cache-routes-v1" in probe.capabilities else None
            )
            signature = (displayed, profile, probe.device_theme, targets, stamps,
                         probe.capabilities, binding[1], window.home_target, window.footer_navigation,
                         footer_revision, page_revision)
            request = Preparation(signature, displayed, profile, probe.device_theme, binding[1],
                                  targets, stamps, probe.capabilities)
        except (OSError, ValueError) as exc:
            self.reset()
            controller.scheduler.update_plan(None)
            message = f"Cannot prepare ranked pages: {exc}"
            if message != controller._last_error:
                controller._last_error = message
                controller.failed.emit(message)
            return
        controller._last_error = ""
        if self.request is None or request.signature != self.request.signature:
            self.reset()
            controller.scheduler.update_plan(None)
            self.request = request
            self.phase = "preparing"
            self.timer.start()
        if self.job is not None and self.job.done():
            try:
                result = self.job.result()
            except (OSError, RuntimeError, ValueError) as exc:
                if self.job_request == self.request:
                    self.phase = "failed"
                    self.timer.stop()
                    controller.failed.emit(f"Cannot prepare ranked pages: {exc}")
                else:
                    _logger.warning("Discarded obsolete page preparation failed: %s", exc)
            else:
                if self.job_request == self.request:
                    self.keys, self.prepared_targets, self.route_targets = result
                    self.phase = "ready"
            self.job = None
            self.job_request = None
        if self.phase == "preparing" and self.job is None:
            self.job_request = self.request
            self.job = self.executor.submit(prepare_keys, self.request, probe.icon_base)
        if self.phase == "ready" and self.keys is not None and self._can_pin():
            try:
                self.phase = "pinning"
                routes = None
                if {"page-prepare-v1", "cache-routes-v1"} & probe.capabilities:
                    routes = navigation_routes(
                        window.profiles,
                        current=PageRef(profile.id, profile.pages[index].id),
                        configured_home=home,
                        footer=window.footer_navigation,
                        prepared_targets=self.route_targets,
                        footer_revision=footer_revision,
                        extended_routes="cache-routes-v1" in probe.capabilities,
                        page_revision=page_revision,
                    )
                probe.begin_pin_update(displayed[0], self.keys, routes)
            except (RuntimeError, ValueError) as exc:
                self.phase = "failed"
                self.timer.stop()
                controller.failed.emit(f"Cannot pin ranked pages: {exc}")
        if (self.phase == "scheduled" and controller.scheduler.plan is None
                and controller.scheduler.priority is None and not controller.scheduler.events
                and probe.pending_transfer is None and not probe.prefetch_active):
            self.phase = "pinned"
        if self.phase == "pinned":
            controller._displayed = displayed
            controller._profile = profile
            controller._theme = probe.device_theme
            controller._revision += 1
            controller.scheduler.update_plan(PrefetchPlan(displayed[0], controller._revision, self.prepared_targets))
            self.phase = "scheduled"
            self.timer.stop()
