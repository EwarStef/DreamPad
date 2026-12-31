"""Windows computer health sampling, active only while requested by the device."""

from __future__ import annotations

from dataclasses import dataclass
import ctypes
from ctypes import wintypes
import shutil
import time

import psutil
from PySide6.QtCore import QObject, QProcess, QTimer, Signal


METRICS = ("cpu", "ram", "disk", "gpu", "network")


def local_mount_points() -> tuple[str, ...]:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.FindFirstVolumeW.argtypes = (wintypes.LPWSTR, wintypes.DWORD)
    kernel.FindFirstVolumeW.restype = wintypes.HANDLE
    kernel.FindNextVolumeW.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD)
    kernel.FindNextVolumeW.restype = wintypes.BOOL
    kernel.FindVolumeClose.argtypes = (wintypes.HANDLE,)
    kernel.FindVolumeClose.restype = wintypes.BOOL
    kernel.GetVolumePathNamesForVolumeNameW.argtypes = (
        wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    )
    kernel.GetVolumePathNamesForVolumeNameW.restype = wintypes.BOOL
    kernel.GetDriveTypeW.argtypes = (wintypes.LPCWSTR,)
    kernel.GetDriveTypeW.restype = wintypes.UINT
    volume = ctypes.create_unicode_buffer(1024)
    handle = kernel.FindFirstVolumeW(volume, len(volume))
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    paths: list[str] = []
    try:
        while True:
            required = wintypes.DWORD()
            kernel.GetVolumePathNamesForVolumeNameW(volume.value, None, 0, ctypes.byref(required))
            error = ctypes.get_last_error()
            if not required.value:
                raise ctypes.WinError(error)
            buffer = ctypes.create_unicode_buffer(required.value)
            if not kernel.GetVolumePathNamesForVolumeNameW(volume.value, buffer, len(buffer), ctypes.byref(required)):
                raise ctypes.WinError(ctypes.get_last_error())
            for path in buffer[:required.value].split("\0"):
                if path and kernel.GetDriveTypeW(path) == 3:
                    paths.append(path)
            if not kernel.FindNextVolumeW(handle, volume, len(volume)):
                error = ctypes.get_last_error()
                if error != 18:
                    raise ctypes.WinError(error)
                break
    finally:
        if not kernel.FindVolumeClose(handle):
            raise ctypes.WinError(ctypes.get_last_error())
    return tuple(sorted(paths, key=str.casefold))


@dataclass(frozen=True)
class HealthSample:
    cpu: float | None
    ram: tuple[int, int] | None
    disks: tuple[tuple[str, int, int], ...] | None
    gpu: tuple[int, int] | None
    network: tuple[int, int] | None


class ComputerHealth(QObject):
    sampled = Signal(object)
    error = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.sample)
        self.gpu_process = QProcess(self)
        self.gpu_process.finished.connect(self.gpu_finished)
        self.gpu_process.errorOccurred.connect(self.gpu_error)
        self.gpu_timeout = QTimer(self)
        self.gpu_timeout.setSingleShot(True)
        self.gpu_timeout.timeout.connect(self.gpu_timed_out)
        self.enabled: frozenset[str] = frozenset()
        self.previous_cpu: tuple[float, float] | None = None
        self.previous_network: tuple[float, int, int] | None = None
        self.gpu: tuple[int, int] | None = None
        self.gpu_executable: str | None = None

    def start(self, enabled: frozenset[str]) -> None:
        self.stop()
        self.enabled = enabled
        if "gpu" in enabled:
            self.gpu_executable = shutil.which("nvidia-smi")
            if not self.gpu_executable:
                self.error.emit("NVIDIA GPU memory unavailable: nvidia-smi was not found.")
        self.timer.start()
        self.sample()

    def stop(self) -> None:
        self.timer.stop()
        self.gpu_timeout.stop()
        self.enabled = frozenset()
        if self.gpu_process.state() != QProcess.ProcessState.NotRunning:
            self.gpu_process.kill()
            if not self.gpu_process.waitForFinished(1000):
                self.error.emit("Could not stop the NVIDIA GPU memory query.")
        self.previous_cpu = None
        self.previous_network = None
        self.gpu = None
        self.gpu_executable = None

    def sample(self) -> None:
        enabled = self.enabled
        cpu = None
        ram = None
        disks = None
        network = None
        if "cpu" in enabled:
            try:
                times = psutil.cpu_times()
                total, idle = sum(times), times.idle + getattr(times, "iowait", 0.0)
                previous = self.previous_cpu
                self.previous_cpu = (total, idle)
                if previous is not None and total > previous[0]:
                    cpu = max(0.0, min(100.0, 100.0 * (1.0 - (idle - previous[1]) / (total - previous[0]))))
            except (OSError, RuntimeError, psutil.Error) as exc:
                self.error.emit(f"CPU usage unavailable: {exc}")
        if "ram" in enabled:
            try:
                memory = psutil.virtual_memory()
                ram = (memory.total - memory.available, memory.total)
            except (OSError, RuntimeError, psutil.Error) as exc:
                self.error.emit(f"RAM usage unavailable: {exc}")
        if "disk" in enabled:
            try:
                values = []
                for mount in local_mount_points():
                    encoded_mount = mount.encode("utf-8")
                    if (not encoded_mount or len(encoded_mount) > 128
                            or any(byte < 32 or byte == 127 for byte in encoded_mount)):
                        raise ValueError(f"unsupported mount point: {mount}")
                    usage = psutil.disk_usage(mount)
                    values.append((mount, usage.used, usage.total))
                if len(values) > 64:
                    raise ValueError("more than 64 local mount points")
                disks = tuple(values)
            except (OSError, RuntimeError, ValueError, psutil.Error) as exc:
                self.error.emit(f"Disk usage unavailable: {exc}")
        if "network" in enabled:
            try:
                counters = psutil.net_io_counters()
                if counters is None:
                    raise RuntimeError("no network counters")
                now = time.monotonic()
                previous = self.previous_network
                self.previous_network = (now, counters.bytes_recv, counters.bytes_sent)
                if previous is not None and now > previous[0]:
                    network = (max(0, int((counters.bytes_recv - previous[1]) / (now - previous[0]))),
                               max(0, int((counters.bytes_sent - previous[2]) / (now - previous[0]))))
            except (OSError, RuntimeError, psutil.Error) as exc:
                self.error.emit(f"Network traffic unavailable: {exc}")
        if ("gpu" in enabled and self.gpu_executable
                and self.gpu_process.state() == QProcess.ProcessState.NotRunning):
            self.gpu_process.start(self.gpu_executable, [
                "--id=0", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits",
            ])
            self.gpu_timeout.start(2000)
        self.sampled.emit(HealthSample(cpu, ram, disks, self.gpu if "gpu" in enabled else None, network))

    def gpu_finished(self, exit_code: int, exit_status: QProcess.ExitStatus) -> None:
        self.gpu_timeout.stop()
        if not self.timer.isActive() or "gpu" not in self.enabled:
            return
        if exit_status != QProcess.ExitStatus.NormalExit or exit_code != 0:
            self.gpu = None
            message = bytes(self.gpu_process.readAllStandardError()).decode("utf-8", errors="replace").strip()
            self.error.emit(f"NVIDIA GPU memory unavailable: {message or 'query failed'}")
            return
        try:
            used, total = (int(value.strip()) for value in bytes(self.gpu_process.readAllStandardOutput()).split(b","))
            if used < 0 or total <= 0 or used > total:
                raise ValueError("invalid memory values")
            self.gpu = (used * 1024 * 1024, total * 1024 * 1024)
        except ValueError as exc:
            self.gpu = None
            self.error.emit(f"NVIDIA GPU memory unavailable: {exc}")

    def gpu_error(self, _error: QProcess.ProcessError) -> None:
        self.gpu_timeout.stop()
        if "gpu" in self.enabled:
            self.gpu = None
            self.error.emit(f"NVIDIA GPU memory query failed: {self.gpu_process.errorString()}")

    def gpu_timed_out(self) -> None:
        self.gpu = None
        self.gpu_process.kill()
        self.error.emit("NVIDIA GPU memory query timed out.")
