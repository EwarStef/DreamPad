"""Coordinate locally displayed neighbouring pages without background transfers."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QMessageBox

from .adaptive_cache import PageRef
from .experimental_adaptive_targets import navigation_route_targets
from .experimental_prepared_page import prepare_page
from .local_navigation_protocol import LocalNavigationSession, LocalPage, Receipt, Route
from .localization import translate
from .profiles import Profile, is_home_page

if TYPE_CHECKING:
    from .app import MainWindow
    from .experimental_pin_probe import ExperimentalPinProbe

_logger = logging.getLogger(__name__)
_CAPABILITIES = frozenset({
    "local-cache-nav-v1", "cache-routes-v1", "cache-pin-v1", "page-cache-v1",
    "icon-bulk-v1", "icon-cache-v2", "page-flow-v1",
})


def _log_local_page(event: LocalPage, outcome: str, received_ns: int) -> None:
    _logger.info(
        "DREAMPAD_PERF event=local_cache_page outcome=%s received_ns=%d action=%s "
        "source_transfer=%s transfer=%s sequence=%d",
        outcome, received_ns, event.route.action, event.source_transfer, event.transfer, event.sequence,
    )


class LocalCacheNavigation(QObject):
    def __init__(self, window: MainWindow, probe: ExperimentalPinProbe) -> None:
        super().__init__(window)
        self.window = window
        self.probe = probe
        self.phase = "idle"
        self.session: LocalNavigationSession | None = None
        self.routes: dict[str, int] = {}
        self.route_pages: dict[str, tuple] = {}
        self.visited: dict[tuple, str] = {}
        self.published: dict[str, tuple[dict[str, str], int]] = {}
        self._publishing: tuple[dict[str, str], int] | None = None
        self.status_pending = False
        self.source_profile: str | None = None
        self.source_context: tuple[bool, str | None, tuple[str, str | None] | None] | None = None
        self.deferred: tuple[str, str] | None = None
        self.resync_send_allowed = False
        self.resync_binding: tuple[str, str] | None = None
        self.deadline = 0.0
        self.next_retry = 0.0
        self.next_scan = 0.0
        self._page_observed: tuple[str, str, int] | None = None
        self._arm_timing: tuple[int, int, int] | None = None
        self._pin_finished_ns = 0
        self.closed = False
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.refresh)
        probe.page_sent.connect(self._page_sent)
        probe.page_send_error.connect(self._page_error)
        probe.pin_finished.connect(self._pin_finished)
        probe.pin_failed.connect(self._pin_failed)
        probe.local_cache_page.connect(self._local_page)
        probe.local_cache_arm_reply.connect(self._arm_reply)
        probe.local_cache_disarm_reply.connect(self._disarm_reply)
        probe.local_cache_reject_reply.connect(self._reject_reply)
        probe.local_cache_resync_ok.connect(self._resync_reply)
        probe.local_cache_error.connect(self._error)
        probe.local_cache_status.connect(self._show_status)
        self.status_timer = QTimer(self)
        self.status_timer.setSingleShot(True)
        self.status_timer.setInterval(3000)
        self.status_timer.timeout.connect(self._status_timeout)
        self.timer.start()

    def close(self) -> None:
        self.closed = True
        self.timer.stop()

    def _error(self, message: str) -> None:
        _logger.warning("%s", message)
        self.window.page_transfer_status.setText(message)
        self.phase = "idle"
        self.session = None
        self.routes.clear()
        self.route_pages.clear()
        self.source_context = None
        self.deferred = None
        self.visited.clear()
        self.published.clear()
        if self.probe.port.isOpen():
            self.probe.close()

    def _reset(self) -> None:
        self.phase = "idle"
        self.session = None
        self.routes.clear()
        self.route_pages.clear()
        self.source_profile = None
        self.source_context = None
        self.resync_binding = None
        self.deadline = self.next_retry = 0.0
        self._arm_timing = None
        self._pin_finished_ns = 0
        if self.deferred is not None:
            QTimer.singleShot(0, self._run_deferred)

    def _run_deferred(self) -> None:
        if self.closed or self.phase != "idle" or self.deferred is None:
            return
        if not self.probe.connected or not self.probe.port.isOpen():
            self.deferred = None
            self.window.page_transfer_status.setText("Cannot send the deferred page: device disconnected.")
            return
        profile_id, page_id = self.deferred
        self.deferred = None
        profile = next((p for p in self.window.profiles if p.id == profile_id and p.enabled), None)
        index = next((i for i, page in enumerate(profile.pages) if page.id == page_id), -1) if profile else -1
        if profile is None or index < 0:
            self.window.page_transfer_status.setText("Cannot send page: the selected page no longer exists.")
            return
        self.window.send_profile_page(profile, index)

    def defer_page(self, profile: Profile, index: int) -> bool:
        if self.closed or self.phase == "idle" or self.resync_send_allowed:
            return False
        if not 0 <= index < len(profile.pages):
            raise ValueError("Invalid deferred page index")
        self.deferred = (profile.id, profile.pages[index].id)
        if self.phase == "pinning":
            self.probe.cancel_pin_update()
        elif self.phase == "armed":
            self._start_disarm()
        return True

    def _page_key(self, profile: Profile, index: int) -> str:
        probe = self.probe
        background = None
        if "icon-background-v1" in probe.capabilities:
            background = "#0b112b" if probe.device_theme == "dark" else "#f2f5ff"
        return prepare_page(
            profile.pages[index], index, len(profile.pages), self.window.device_page_buttons(profile, index),
            icon_base=probe.icon_base, fast_icons=True, cache_icons=True, fast_reference=True,
            clock_supported="clock-v1" in probe.capabilities, home=is_home_page(profile, index),
            icon_background=background,
        ).key

    def _current(self) -> tuple[Profile, int] | None:
        from .app import display_page_key

        displayed = self.window._displayed_page
        if displayed is None or self.window._pending_display_page is not None:
            return None
        profile = next((p for p in self.window.profiles if p.id == displayed[1][0] and p.enabled), None)
        index = displayed[1][1]
        if (profile is None or not 0 <= index < len(profile.pages) or len(profile.pages) != displayed[2]
                or profile.selected_page_index != index or display_page_key(profile, index) != displayed[1]):
            return None
        if self.window._integration_jobs or self.window._integration_icon_dirty:
            return None
        return profile, index

    def _foreground_context(self) -> tuple[bool, str | None, tuple[str, str | None] | None]:
        automatic = self.window.auto_send_profile.isChecked()
        foreground = self.window.foreground_profile
        return (
            automatic,
            foreground.id if automatic and foreground is not None else None,
            self.window._navigation_override if automatic else None,
        )

    def _candidate_routes(self, profile: Profile, index: int, transfer: str) -> list[tuple[str, str, Profile, int]]:
        window, probe = self.window, self.probe
        footer_guard = probe.footer_guard
        footer_revision = (
            footer_guard.committed.token
            if footer_guard is not None and footer_guard.committed is not None
            and footer_guard.committed.config == window.footer_navigation else None
        )
        page_revision = (
            window.prepare_page_menu_revision(transfer, profile)
            if "local-cache-page-menu-v1" in probe.capabilities else None
        )
        home = PageRef(*window.home_target) if window.home_target is not None else None
        current = PageRef(profile.id, profile.pages[index].id)
        candidates = navigation_route_targets(
            window.profiles, current=current, configured_home=home, footer=window.footer_navigation,
            footer_revision=footer_revision, extended_routes=True, page_revision=page_revision,
        )
        indexed = {
            PageRef(p.id, page.id): (p, target)
            for p in window.profiles if p.enabled for target, page in enumerate(p.pages)
        }
        result = [
            (action, context, *indexed[reference])
            for action, context, reference in candidates
            if reference != current and reference in indexed
            and (action in ("next", "previous")
                 or (action.startswith("page") and "local-cache-page-menu-v1" in probe.capabilities)
                 or (not action.startswith("page") and "local-cache-extra-v1" in probe.capabilities))
        ]
        if "local-cache-prof-menu-v1" in probe.capabilities:
            available = tuple((item.id, item.name) for item in window.profiles if item.enabled)
            snapshot = window._profile_menu_snapshot
            revision = (
                snapshot[1] if snapshot is not None and snapshot[0] == transfer and snapshot[2] == available
                else window.prepare_profile_menu_revision(transfer, available)
            )
            if revision is not None:
                profiles = {item.id: item for item in window.profiles if item.enabled}
                profile_routes = [
                    (f"prof{number}", revision, profiles[identifier], profiles[identifier].selected_page_index)
                    for number, (identifier, _) in enumerate(available[:10000])
                    if 0 <= profiles[identifier].selected_page_index < len(profiles[identifier].pages)
                    and PageRef(identifier, profiles[identifier].pages[profiles[identifier].selected_page_index].id)
                    != current
                    and (window.auto_send_profile.isChecked()
                         or window.list.currentRow() != window.profiles.index(profiles[identifier]))
                ]
                first_page = next((i for i, route in enumerate(result) if route[0].startswith("page")), len(result))
                result[first_page:first_page] = profile_routes
        return result

    def _page_sent(self, _message: str) -> None:
        if self.closed:
            return
        displayed, binding = self.window._displayed_page, self.probe.displayed_cache_binding
        if displayed is not None and binding is not None and binding[0] == displayed[0]:
            self._remember(displayed[1], binding[1])
            self.next_scan = 0.0
            self._page_observed = (binding[0], "page_sent", time.perf_counter_ns())
            QTimer.singleShot(0, self.refresh)
        if self.phase == "resync-loading":
            if displayed is None or binding is None or binding[0] != displayed[0]:
                self._error("Cannot confirm the resynchronized page identity.")
                return
            self.resync_binding = binding
            self.phase = "resync-ack"
            self.next_retry = 0.0
            self.deadline = time.monotonic() + 10
            self.refresh()

    def _remember(self, page: tuple, key: str) -> None:
        self.visited.pop(page, None)
        self.visited[page] = key
        if len(self.visited) > 12:
            del self.visited[next(iter(self.visited))]

    def _page_error(self, message: str) -> None:
        if self.closed:
            return
        if self.phase in ("resync-loading", "resync-ack"):
            self._error(f"Cannot resynchronize local navigation: {message}")
        elif self.phase == "armed":
            self._start_disarm()

    def _start(self) -> None:
        from .app import display_page_key

        started_ns = time.perf_counter_ns()
        probe, window = self.probe, self.window
        current = self._current()
        binding = probe.displayed_cache_binding
        if (window.adaptive_cache_checkbox.isChecked() or window.adaptive_cache_runtime is not None
                or current is None or binding is None
                or not _CAPABILITIES.issubset(probe.capabilities) or not probe.prefetch_ready()
                or probe.pending_transfer is not None or probe.pending_footer_transfer is not None
                or probe.pending_display_brightness is not None or probe.pending_page_display is not None):
            return
        profile, index = current
        displayed = window._displayed_page
        if displayed is None or binding[0] != displayed[0]:
            return
        try:
            candidates = self._candidate_routes(profile, index, binding[0])
            if self._page_key(profile, index) != binding[1]:
                return
            routes = []
            indices: dict[str, int] = {}
            route_pages: dict[str, tuple] = {}
            keys = [binding[1]]
            for action, context, target_profile, target in candidates:
                page = display_page_key(target_profile, target)
                known = self.visited.get(page)
                if (known is not None and (known in keys or len(keys) < 12)
                        and self._page_key(target_profile, target) == known):
                    routes.append(Route(action, context, known))
                    indices[action] = target
                    route_pages[action] = page
                    if known not in keys:
                        keys.append(known)
                    if len(routes) == 37:
                        break
            if not routes:
                return
            session = LocalNavigationSession(uuid4().hex, *binding)
            session.publish(tuple(routes))
            self._publishing = (
                {route.action: self._route_name(route_pages[route.action]) for route in routes}, len(candidates),
            )
            self.session = session
            self.routes = indices
            self.route_pages = route_pages
            self.source_profile = profile.id
            self.source_context = self._foreground_context()
            self.phase = "pinning"
            observed = self._page_observed
            observed_ns = observed[2] if observed is not None and observed[0] == binding[0] else 0
            self._arm_timing = (observed_ns, started_ns, time.perf_counter_ns())
            probe.begin_pin_update(binding[0], tuple(keys), tuple((r.action, r.context, r.key) for r in routes))
        except (OSError, RuntimeError, ValueError) as exc:
            _logger.warning("Cannot prepare local navigation: %s", exc)
            self._reset()

    def _pin_finished(self, cancelled: bool) -> None:
        if self.phase != "pinning":
            return
        if cancelled or self.deferred is not None or not self._authorization_current():
            self._reset()
            return
        self._pin_finished_ns = time.perf_counter_ns()
        self.phase = "arming"
        self.deadline = time.monotonic() + 8
        self.next_retry = 0.0
        self.refresh()

    def _pin_failed(self, message: str) -> None:
        if self.phase == "pinning":
            self.window.page_transfer_status.setText(f"Cannot publish local navigation: {message}")
            self._reset()

    def _arm_reply(self, line: bytes) -> None:
        if self.phase != "arming" or self.session is None or self.probe.session_nonce is None:
            return
        try:
            self.session.arm_reply(line, self.probe.session_nonce)
        except ValueError as exc:
            self._error(str(exc))
            return
        self.phase = "armed"
        if self._publishing is not None:
            self.published.pop(self.session.source_key, None)
            self.published[self.session.source_key] = self._publishing
            if len(self.published) > 12:
                del self.published[next(iter(self.published))]
        if self.deferred is not None or not self._authorization_current():
            self._start_disarm()
            return
        if self._arm_timing is not None:
            observed_ns, started_ns, pin_started_ns = self._arm_timing
            observed = self._page_observed
            origin = observed[1] if observed is not None and observed[0] == self.session.source_transfer else "unknown"
            armed_ns = time.perf_counter_ns()
            wait_us = (started_ns - observed_ns) // 1000 if observed_ns else -1
            self.window.record_firmware_timing_line(
                f"HOST_ROUTE_ARM origin={origin} transfer={self.session.source_transfer} "
                f"wait_us={wait_us} prepare_us={(pin_started_ns - started_ns) // 1000} "
                f"pin_us={(self._pin_finished_ns - pin_started_ns) // 1000} "
                f"arm_us={(armed_ns - self._pin_finished_ns) // 1000} "
                f"total_us={(armed_ns - observed_ns) // 1000 if observed_ns else -1} "
                f"routes={len(self.session.routes)}"
            )
            self._arm_timing = None

    def _route_name(self, page: tuple) -> str:
        profile = next((item for item in self.window.profiles if item.id == page[0]), None)
        if profile is None or not 0 <= page[1] < len(profile.pages):
            return "?"
        return f"{profile.name} / {profile.pages[page[1]].name}"

    def request_status(self) -> None:
        try:
            self.probe.request_local_cache_status()
        except (OSError, RuntimeError) as exc:
            self.window.page_transfer_status.setText(str(exc))
            return
        self.status_pending = True
        self.status_timer.start()

    def _status_timeout(self) -> None:
        self.status_pending = False
        self.window.page_transfer_status.setText("DreamPad did not report its routes.")

    def describe_status(self, status: dict) -> str:
        def text(source: str) -> str:
            return translate(self.window, source)

        states = {"inactive": "off", "ready": "ready", "pending": "synchronizing",
                  "resync": "synchronizing", "resynced": "synchronizing"}
        lines = [
            f"{text('Local page switching:')} {text(states.get(status['state'], status['state']))}",
            f"{text('Pages stored on DreamPad:')} {status['cached_pages']}/12",
            f"{text('Routes active for the current page:')} {status['live_routes']}",
        ]
        names = {key: self._route_name(page) for page, key in self.visited.items()}
        titles = ("Last armed routes", "Previously armed routes")
        for slot, (key, page_index, actions) in sorted(status["sets"].items()):
            if key is None:
                continue
            page = names.get(key, f"{text('unknown page')} ({page_index + 1})")
            lines.append("")
            lines.append(f"{text(titles[slot])} — {page}: {len(actions)}")
            targets, candidates = self.published.get(key, ({}, None))
            lines.extend(f"  {action} → {targets.get(action, '?')}" for action in actions)
            if candidates is None:
                lines.append(text("DreamApp has no record of this route set."))
                continue
            lines.append(f"{text('Prepared by DreamApp (of possible):')} {len(targets)}/{candidates}")
            if set(targets) == set(actions):
                lines.append(text("DreamPad matches DreamApp: yes"))
            else:
                lines.append(
                    f"{text('DreamPad matches DreamApp: no')}; {text('missing:')} "
                    f"{', '.join(sorted(set(targets) - set(actions))) or '-'}; {text('extra:')} "
                    f"{', '.join(sorted(set(actions) - set(targets))) or '-'}"
                )
        return "\n".join(lines)

    def _show_status(self, status: dict) -> None:
        if not self.status_pending or self.closed:
            return
        self.status_pending = False
        self.status_timer.stop()
        QMessageBox.information(
            self.window, translate(self.window, "DreamPad routes"), self.describe_status(status),
        )

    def _start_disarm(self) -> None:
        if self.session is None:
            self._reset()
            return
        self.phase = "disarming"
        self.deadline = time.monotonic() + 10
        self.next_retry = 0.0
        self.refresh()

    def _disarm_reply(self, line: bytes) -> None:
        if self.phase != "disarming" or self.session is None or self.probe.session_nonce is None:
            return
        try:
            if self.session.disarm_reply(line, self.probe.session_nonce):
                self._reset()
                self.next_scan = 0.0
                QTimer.singleShot(0, self.refresh)
        except ValueError as exc:
            self._error(str(exc))

    def _valid_event(self, action: str, target_key: str, *, selected: bool = False) -> bool:
        from .app import display_page_key

        current = self._current()
        session = self.session
        if current is None or session is None or action not in self.routes:
            return False
        profile, index = current
        target = self.routes[action]
        displayed = self.window._displayed_page
        route_page = self.route_pages.get(action)
        target_profile = next(
            (item for item in self.window.profiles if route_page is not None
             and item.id == route_page[0] and item.enabled), None,
        )
        if (displayed is None or profile.id != self.source_profile
                or self._foreground_context() != self.source_context
                or displayed[0] != session.source_transfer or self.probe.pending_transfer is not None
                or target_profile is None or not 0 <= target < len(target_profile.pages)
                or display_page_key(target_profile, target) != route_page):
            return False
        if action in ("next", "previous"):
            if target_profile.id != profile.id or target != index + (1 if action == "next" else -1):
                return False
        elif action == f"page{target}":
            route = session.routes[action]
            snapshot = self.window._page_menu_snapshot
            if target_profile.id != profile.id or (selected and (snapshot is None or snapshot[:3] != (
                    displayed[0], route.context, profile.id)
                    or snapshot[3] != tuple((page.id, page.name) for page in profile.pages)
                    or not snapshot[4] <= target < snapshot[4] + snapshot[5])):
                return False
        elif action.startswith("prof"):
            route = session.routes[action]
            snapshot = self.window._profile_menu_snapshot
            available = tuple((item.id, item.name) for item in self.window.profiles if item.enabled)
            number = int(action[4:])
            if (number >= len(available) or available[number][0] != target_profile.id
                    or target != target_profile.selected_page_index
                    or (selected and (snapshot is None or snapshot[:3] != (displayed[0], route.context, available)
                                      or not snapshot[3] <= number < snapshot[3] + snapshot[4]))):
                return False
        else:
            route = session.routes[action]
            if not any(
                (candidate, context, candidate_profile.id, candidate_index)
                == (action, route.context, target_profile.id, target)
                for candidate, context, candidate_profile, candidate_index
                in self._candidate_routes(profile, index, displayed[0])
            ):
                return False
        return (self._page_key(profile, index) == session.source_key
                and self._page_key(target_profile, target) == target_key)

    def _authorization_current(self) -> bool:
        if self.session is None:
            return False
        try:
            return all(self._valid_event(action, route.key) for action, route in self.session.routes.items())
        except (OSError, ValueError) as exc:
            _logger.warning("Cannot validate local navigation authorization: %s", exc)
            return False

    def _local_page(self, line: bytes) -> None:
        received_ns = time.perf_counter_ns()
        session, nonce = self.session, self.probe.session_nonce
        if self.closed or session is None or nonce is None:
            self._error("Local page arrived without an active navigation session.")
            return
        if session.failed:
            try:
                session.reject_unexpected(line, nonce)
                if self.phase == "rejecting" and session.rejected is not None:
                    self.probe.reject_local_cache(session, session.rejected)
            except (OSError, RuntimeError, ValueError) as exc:
                self._error(f"Cannot retry local navigation rejection: {exc}")
            return
        try:
            receipt, event = session.receive(line, nonce)
        except ValueError:
            try:
                event = session.reject_unexpected(line, nonce)
            except ValueError as exc:
                self._error(f"Cannot identify the local page: {exc}")
                return
            _log_local_page(event, "rejected", received_ns)
            self._start_rejection()
            return
        except RuntimeError as exc:
            self._error(f"Local navigation requires resynchronization: {exc}")
            return
        if receipt is Receipt.CONFIRMED_RETRY:
            try:
                self.probe.acknowledge_local_cache(session, event)
            except (OSError, RuntimeError, ValueError) as exc:
                self._error(str(exc))
            return
        if receipt is Receipt.PENDING_RETRY:
            return
        try:
            valid = self._valid_event(event.route.action, event.route.key, selected=True)
        except (OSError, ValueError) as exc:
            _logger.warning("Cannot validate locally displayed page: %s", exc)
            valid = False
        action = event.route.action
        target = self.routes.get(action, -1)
        if valid and (action in ("next", "previous") or action.startswith("page")):
            applied = self.window._handle_device_page_requested(
                event.source_transfer, target, direct=action.startswith("page"),
                local_transfer=event.transfer, defer_local_effects=True,
            )
        elif valid:
            applied = self.window.apply_local_cache_target(
                event.source_transfer, self.route_pages[action][0], target, event.transfer, action,
            )
        else:
            applied = False
        if not applied:
            _log_local_page(event, "rejected", received_ns)
            session.reject(event)
            self._start_rejection()
            return
        session.confirm(event)
        if event.route.action.startswith("page"):
            self.window._page_menu_snapshot = None
        elif event.route.action.startswith("prof"):
            self.window._profile_menu_snapshot = None
        _log_local_page(event, "accepted", received_ns)
        self.probe.displayed_cache_binding = (event.transfer, event.route.key)
        self._page_observed = (event.transfer, "local_event", received_ns)
        displayed = self.window._displayed_page
        if displayed is not None:
            self._remember(displayed[1], event.route.key)
        try:
            self.probe.acknowledge_local_cache(session, event)
        except (OSError, RuntimeError, ValueError) as exc:
            self._error(str(exc))
            return
        self._start_disarm()
        if self.session is None:
            return
        self.window._pending_display_page = displayed
        self.window.on_page_sent(f"Local page {target + 1} displayed.")

    def _start_rejection(self) -> None:
        self.phase = "rejecting"
        self.deadline = time.monotonic() + 10
        self.next_retry = 0.0
        self.refresh()

    def _reject_reply(self, line: bytes) -> None:
        if self.phase != "rejecting" or self.session is None or self.probe.session_nonce is None:
            return
        try:
            self.session.rejection_reply(line, self.probe.session_nonce)
        except ValueError as exc:
            self._error(str(exc))
            return
        self.phase = "resync-wait"
        self.deadline = time.monotonic() + 30
        self.refresh()

    def _resync_page(self) -> None:
        if self.probe.pending_transfer is not None or self.window._pending_display_page is not None:
            return
        candidate = self.deferred
        if (candidate is None and self.window.auto_send_profile.isChecked()
                and self.window._navigation_override is None and self.window.foreground_profile is not None):
            profile = self.window.foreground_profile
            if 0 <= profile.selected_page_index < len(profile.pages):
                candidate = (profile.id, profile.pages[profile.selected_page_index].id)
        if candidate is None:
            profile = next((p for p in self.window.profiles if p.id == self.source_profile and p.enabled), None)
            if profile is not None and 0 <= profile.selected_page_index < len(profile.pages):
                candidate = (profile.id, profile.pages[profile.selected_page_index].id)
        if candidate is None:
            self._error("Cannot choose an authoritative page for local resynchronization.")
            return
        profile = next((p for p in self.window.profiles if p.id == candidate[0] and p.enabled), None)
        index = next((i for i, p in enumerate(profile.pages) if p.id == candidate[1]), -1) if profile else -1
        if profile is None or index < 0:
            self._error("The authoritative page for local resynchronization no longer exists.")
            return
        self.deferred = None
        self.phase = "resync-loading"
        self.resync_send_allowed = True
        try:
            self.window.send_profile_page(profile, index)
        finally:
            self.resync_send_allowed = False
        if self.phase == "resync-loading" and self.probe.pending_transfer is None:
            self._error("The authoritative page transfer could not be started.")

    def _resync_reply(self, line: bytes) -> None:
        if (self.phase != "resync-ack" or self.session is None or self.probe.session_nonce is None
                or self.resync_binding is None):
            return
        try:
            self.session.confirm_resync(line, self.probe.session_nonce, *self.resync_binding)
        except ValueError as exc:
            self._error(str(exc))
            return
        self._reset()

    def refresh(self) -> None:
        if self.closed:
            return
        if not self.probe.connected or not self.probe.port.isOpen():
            if self.deferred is not None:
                self.window.page_transfer_status.setText("Cannot send the deferred page: device disconnected.")
                self.deferred = None
            if self.phase != "idle":
                self._reset()
            self.visited.clear()
            return
        now = time.monotonic()
        if self.phase == "idle":
            if self.deferred is None and now >= self.next_scan:
                self.next_scan = now + 1
                self._start()
            return
        if self.phase == "pinning":
            return
        if self.phase == "armed":
            if (self.session is None or self._current() is None
                    or self._foreground_context() != self.source_context
                    or self.probe.displayed_cache_binding != (
                    self.session.source_transfer, self.session.source_key) or not _CAPABILITIES.issubset(
                        self.probe.capabilities) or self.window.adaptive_cache_checkbox.isChecked()
                    or self.window.adaptive_cache_runtime is not None):
                self._start_disarm()
            return
        if now >= self.deadline:
            self._error("Local navigation synchronization timed out.")
            return
        if self.phase == "resync-wait":
            self._resync_page()
            return
        if self.phase == "resync-loading" or now < self.next_retry or self.session is None:
            return
        self.next_retry = now + 0.5
        try:
            if self.phase == "arming":
                self.probe.arm_local_cache(self.session)
            elif self.phase == "disarming":
                self.probe.disarm_local_cache(self.session)
            elif self.phase == "rejecting" and self.session.rejected is not None:
                self.probe.reject_local_cache(self.session, self.session.rejected)
            elif self.phase == "resync-ack" and self.session.rejected is not None and self.resync_binding is not None:
                self.probe.acknowledge_local_resync(self.session, self.session.rejected, *self.resync_binding)
        except RuntimeError as exc:
            if not self.probe.connected or not self.probe.port.isOpen():
                self._error(str(exc))
        except (OSError, ValueError) as exc:
            self._error(f"Local navigation synchronization failed: {exc}")
