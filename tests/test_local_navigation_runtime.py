from pathlib import Path

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from dreampad.experimental_snapshot_probe import ExperimentalSnapshotProbe
from dreampad.local_navigation_runtime import LocalNavigationRuntime


class Probe(ExperimentalSnapshotProbe):
    frame_completed = Signal(str, int)
    frame_skipped = Signal(str, int, str)

    def __init__(self):
        super().__init__()


class Window(QObject):
    def __init__(self, path, probe=None):
        super().__init__()
        self.path = path
        self.device_probe = probe or Probe()


def test_runtime_wires_components_starts_and_closes_in_order(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    events = []

    class Collector(QObject):
        def __init__(self, path, parent):
            super().__init__(parent)
            events.append(("collector", path))

        def close(self):
            events.append(("collector-close",))

    class Prefetch(QObject):
        failed = Signal(str)

        def __init__(self, window, probe):
            super().__init__(window)
            events.append(("prefetch", window, probe))

        def enable_usage_ranking(self, collector):
            events.append(("ranking", collector))

        def set_enabled(self, enabled):
            events.append(("prefetch-enabled", enabled))

        def close(self):
            self.set_enabled(False)

    class Tracker(QObject):
        def __init__(self, window, probe, collector):
            super().__init__(window)
            events.append(("tracker", window, probe, collector))

        def pause(self):
            events.append(("tracker-pause",))

    class Snapshot(QObject):
        failed = Signal(str)
        progress = Signal(str)

        def __init__(self, prefetch, probe):
            super().__init__(prefetch)
            events.append(("snapshot", prefetch, probe))

        def set_enabled(self, enabled):
            events.append(("snapshot-enabled", enabled))

        def close(self):
            events.append(("snapshot-close",))

    class Navigation(QObject):
        failed = Signal(str)

        def __init__(self, snapshot, probe, tracker, collector):
            super().__init__(snapshot)
            events.append(("navigation", snapshot, probe, tracker, collector))

        def close(self):
            events.append(("navigation-close",))

    import dreampad.local_navigation_runtime as runtime_module

    monkeypatch.setattr(runtime_module, "ExperimentalUsageCollector", Collector)
    monkeypatch.setattr(runtime_module, "ExperimentalPrefetchController", Prefetch)
    monkeypatch.setattr(runtime_module, "ExperimentalFrameUsageTracker", Tracker)
    monkeypatch.setattr(runtime_module, "ExperimentalSnapshotController", Snapshot)
    monkeypatch.setattr(runtime_module, "ExperimentalLocalNavigation", Navigation)

    window = Window(tmp_path / "profiles.json")
    runtime = LocalNavigationRuntime(window)
    runtime.start()
    runtime.close()
    runtime.close()

    assert events[0] == ("collector", window.path.with_name("local-usage.sqlite"))
    assert [event for event in events if event[0] in ("prefetch-enabled", "snapshot-enabled")] == [
        ("prefetch-enabled", True),
        ("snapshot-enabled", True),
        ("prefetch-enabled", False),
    ]
    assert [event[0] for event in events[-5:]] == [
        "navigation-close", "snapshot-close", "tracker-pause", "collector-close", "prefetch-enabled",
    ]
    with pytest.raises(RuntimeError, match="runtime is closed"):
        runtime.start()
    window.device_probe.close()
    app.processEvents()


def test_runtime_rejects_probe_without_snapshot_support(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = Window(Path(tmp_path / "profiles.json"), probe=QObject())
    with pytest.raises(TypeError, match="snapshot-capable"):
        LocalNavigationRuntime(window)
    app.processEvents()


def test_adaptive_cache_routes_button_once_without_snapshot_support(tmp_path, monkeypatch):
    from dreampad.app import MainWindow
    from dreampad.experimental_pin_probe import ExperimentalPinProbe
    from dreampad.revisioned_prefetch_probe import PREFETCH_CAPABILITIES
    from test_device_probe import FakePort

    app = QApplication.instance() or QApplication([])
    pressed = []
    monkeypatch.setattr(MainWindow, "on_device_tile_pressed", lambda self, transfer, slot: pressed.append(slot))
    port = FakePort()
    window = MainWindow(
        tmp_path / "profiles.json",
        device_probe_factory=lambda parent: ExperimentalPinProbe(parent, port),
    )
    window.timer.stop()
    window.auto_usb_timer.stop()
    probe = window.device_probe
    port.opened = True
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = PREFETCH_CAPABILITIES | {"tile-press-v1", "cache-pin-v1"}
    try:
        window.update_page_send_enabled()
        assert window.adaptive_cache_runtime is not None
        probe.tile_pressed.emit("b" * 32, 0)
        assert pressed == [0]
        window.adaptive_cache_checkbox.setChecked(False)
        window.adaptive_cache_checkbox.setChecked(True)
        assert window.adaptive_cache_runtime is not None
        probe.tile_pressed.emit("b" * 32, 0)
        assert pressed == [0, 0]
        assert not any(b" SNAP_" in frame or b" LOCAL_" in frame for frame in port.writes)
    finally:
        if window.adaptive_cache_runtime is not None:
            window.adaptive_cache_checkbox.setChecked(False)
        probe.close()
        window.close()
        app.processEvents()


def test_temporary_capability_loss_keeps_adaptive_usage_session(tmp_path):
    from dreampad.app import MainWindow
    from dreampad.experimental_pin_probe import ExperimentalPinProbe
    from dreampad.revisioned_prefetch_probe import PREFETCH_CAPABILITIES
    from test_device_probe import FakePort

    app = QApplication.instance() or QApplication([])
    port = FakePort()
    window = MainWindow(
        tmp_path / "profiles.json",
        device_probe_factory=lambda parent: ExperimentalPinProbe(parent, port),
    )
    window.timer.stop()
    window.auto_usb_timer.stop()
    probe = window.device_probe
    port.opened = True
    probe.connected = True
    probe.session_nonce = "a" * 32
    capabilities = PREFETCH_CAPABILITIES | {"cache-pin-v1"}
    probe.capabilities = capabilities
    window.update_page_send_enabled()
    runtime = window.adaptive_cache_runtime
    assert runtime is not None
    session = runtime.tracker._session

    probe.capabilities = frozenset()
    probe.capabilities_changed.emit(probe.capabilities)
    assert window.adaptive_cache_runtime is runtime
    assert runtime.tracker._session == session
    assert window.adaptive_cache_checkbox.isEnabled()
    assert runtime.prefetch.scheduler.plan is None

    probe.capabilities = capabilities
    probe.capabilities_changed.emit(probe.capabilities)
    assert window.adaptive_cache_runtime is runtime
    assert runtime.tracker._session == session
    assert window.adaptive_cache_checkbox.isEnabled()
    probe.capabilities = frozenset()
    probe.capabilities_changed.emit(probe.capabilities)
    window.adaptive_cache_checkbox.click()
    assert not window.adaptive_cache_enabled
    assert window.adaptive_cache_runtime is None
    probe.close()
    window.close()
    app.processEvents()
