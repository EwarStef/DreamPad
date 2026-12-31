import pytest
from PySide6.QtWidgets import QApplication

from dreampad.device_probe import DeviceProbe
from test_device_probe import FakePort


CAPABILITIES = (
    "page-v1 page-nav-v1 page-flow-v1 tile-press-v1 icon-raw-v1 icon-bulk-v1 "
    "icon-fit-v1 clock-v1 theme-v1 home-v1 health-v1 profile-menu-v1 home-nav-v1 "
    "profile-grid-v1 grid-20-v1 page-menu-v1 page-display-v1 icon-background-v1 "
    "tile-long-v1 tile-state-v1 display-dim-v1 device-health-v1 footer-nav-v1 "
    "footer-state-v1 footer-revision-v1 footer-mode-v1 icon-cache-v1 icon-cache-v2 "
    "page-cache-v1 page-prefetch-v1 cache-pin-v1 snapshot-sync-v2 local-page-v2 "
    "local-prefetch-v1"
)


def test_fragmented_candidate_capabilities_are_accepted():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.open("COM3")
    nonce = probe.pending
    response = f"DREAMPAD/1 PONG {nonce}\nDREAMPAD/1 CAPS {nonce} {CAPABILITIES}\n".encode()
    assert len(response.splitlines()[1]) == 515
    port.receive(response[:200])
    port.receive(response[200:])
    assert probe.capabilities == frozenset(CAPABILITIES.split())
    probe.close()
    app.processEvents()


@pytest.mark.parametrize(("count", "valid"), [(34, True), (64, True), (65, False)])
def test_capability_count_remains_bounded(count, valid):
    probe = DeviceProbe(port=FakePort())
    probe.awaiting_capabilities = "a" * 32
    values = [f"cap-{index}" for index in range(count)]
    probe.handle_line(("DREAMPAD/1 CAPS " + "a" * 32 + " " + " ".join(values)).encode())
    assert probe.capabilities == frozenset(values if valid else ())
    probe.close()


@pytest.mark.parametrize(("extra", "valid"), [(0, True), (1, False)])
def test_capability_line_length_is_bounded(extra, valid):
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    probe = DeviceProbe(port=port)
    probe.open("COM3")
    nonce = probe.pending
    names = [f"cap-{index:02}".ljust(14, "x") + ("x" if index < 16 else "")
             for index in range(64)]
    names[0] += "x" * extra
    line = f"DREAMPAD/1 CAPS {nonce} {' '.join(names)}"
    assert len(line) == 1024 + extra
    port.receive(f"DREAMPAD/1 PONG {nonce}\n{line}\n".encode())
    assert probe.capabilities == frozenset(names if valid else ())
    probe.close()
    app.processEvents()
