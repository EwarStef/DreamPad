import os
from collections import namedtuple

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from dreampad.computer_health import ComputerHealth


def test_sampling_only_uses_enabled_metrics_and_resets_history(monkeypatch):
    app = QApplication.instance() or QApplication([])
    Times = namedtuple("Times", "idle user")
    values = iter((Times(20, 80), Times(25, 95), Times(30, 100)))
    monkeypatch.setattr("dreampad.computer_health.psutil.cpu_times", lambda: next(values))
    monkeypatch.setattr("dreampad.computer_health.psutil.virtual_memory",
                        lambda: (_ for _ in ()).throw(AssertionError("RAM was sampled")))
    monkeypatch.setattr("dreampad.computer_health.local_mount_points",
                        lambda: (_ for _ in ()).throw(AssertionError("disks were sampled")))
    monkeypatch.setattr("dreampad.computer_health.psutil.net_io_counters",
                        lambda: (_ for _ in ()).throw(AssertionError("network was sampled")))
    sampler = ComputerHealth()
    samples = []
    sampler.sampled.connect(samples.append)
    sampler.start(frozenset({"cpu"}))
    assert samples[-1].cpu is None
    sampler.sample()
    assert samples[-1].cpu == 75.0
    sampler.stop()
    assert not sampler.timer.isActive()
    sampler.start(frozenset({"cpu"}))
    assert samples[-1].cpu is None
    sampler.stop()
    app.processEvents()


def test_disk_failure_is_reported_as_unavailable(monkeypatch):
    app = QApplication.instance() or QApplication([])
    sampler = ComputerHealth()
    samples, errors = [], []
    sampler.sampled.connect(samples.append)
    sampler.error.connect(errors.append)
    monkeypatch.setattr("dreampad.computer_health.local_mount_points",
                        lambda: (_ for _ in ()).throw(OSError("disk unavailable")))
    sampler.start(frozenset({"disk"}))
    assert samples[-1].disks is None
    assert "disk unavailable" in errors[-1]
    sampler.stop()
    app.processEvents()


def test_missing_nvidia_tool_is_reported_without_fabricated_gpu_values(monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr("dreampad.computer_health.shutil.which", lambda _name: None)
    sampler = ComputerHealth()
    samples, errors = [], []
    sampler.sampled.connect(samples.append)
    sampler.error.connect(errors.append)
    sampler.start(frozenset({"gpu"}))
    assert samples[-1].gpu is None
    assert "nvidia-smi was not found" in errors[-1]
    sampler.stop()
    app.processEvents()
