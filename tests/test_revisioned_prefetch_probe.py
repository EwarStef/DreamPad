from dataclasses import replace

import pytest
from PySide6.QtWidgets import QApplication

from dreampad.app import FooterNavigationConfig
from dreampad.device_probe import FooterButton
from dreampad.profiles import Button, PAGE_SIZE, Page
from dreampad.revisioned_prefetch_probe import RevisionedPrefetchProbe
from test_device_probe import FakePort


@pytest.fixture
def connection():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = RevisionedPrefetchProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({"footer-nav-v1", "footer-state-v1", "footer-revision-v1", "footer-mode-v1"})
    negotiate(probe)
    button = Button("footer", "Run", shortcut="Ctrl+A")
    config = (FooterNavigationConfig(button=button), FooterNavigationConfig())
    appearance = (FooterButton("Run", enabled=True), FooterButton())
    yield probe, port, config, appearance
    probe.close()
    app.processEvents()


def negotiate(probe):
    nonce = probe.session_nonce
    probe.awaiting_capabilities = nonce
    capabilities = " ".join(sorted(probe.capabilities))
    probe.handle_line(f"DREAMPAD/1 CAPS {nonce} {capabilities}".encode())
    probe.handle_line(f"DREAMPAD/1 FOOTER_MODE_OK {nonce} 2".encode())
    assert probe.footer_mode_nonce == nonce


def acknowledge(probe):
    revision = probe.pending_footer_transfer
    assert revision is not None
    while probe.pending_footer_sequence is not None:
        probe.handle_line(
            f"DREAMPAD/1 FOOTER_NEXT {probe.session_nonce} {revision} {probe.pending_footer_sequence}".encode()
        )
    probe.handle_line(f"DREAMPAD/1 FOOTER_OK {probe.session_nonce} {revision}".encode())
    return revision


def press(probe, revision, page="b" * 32):
    probe.handle_line(f"DREAMPAD/1 FOOTER_PRESS_V2 {probe.session_nonce} {page} {revision} 0".encode())


def test_action_only_edit_forces_new_revision_and_rejects_old_events(connection):
    probe, _, config, appearance = connection
    events = []
    probe.committed_footer_requested.connect(lambda *args: events.append(args))
    probe.set_footer_configuration(config, appearance)
    old = acknowledge(probe)
    press(probe, old)
    assert events == [("b" * 32, 0)]

    changed = (replace(config[0], button=replace(config[0].button, shortcut="Ctrl+B")), config[1])
    probe.set_footer_configuration(changed, appearance)
    new = probe.pending_footer_transfer
    assert new is not None and new != old
    press(probe, old)
    press(probe, new)
    assert len(events) == 1
    assert acknowledge(probe) == new
    press(probe, old)
    press(probe, new)
    assert events == [("b" * 32, 0), ("b" * 32, 0)]


def test_action_edit_during_transfer_rejects_old_ack_and_forces_resend(connection):
    probe, _, config, appearance = connection
    events = []
    probe.committed_footer_requested.connect(lambda *args: events.append(args))
    probe.set_footer_configuration(config, appearance)
    old = probe.pending_footer_transfer
    changed = (replace(config[0], button=replace(config[0].button, shortcut="Ctrl+B")), config[1])
    probe.set_footer_configuration(changed, appearance)
    assert acknowledge(probe) == old
    new = probe.pending_footer_transfer
    assert new is not None and new != old
    press(probe, old)
    assert not events
    acknowledge(probe)
    press(probe, new)
    assert events == [("b" * 32, 0)]


def test_footer_state_mismatch_and_reconnect_invalidate_revision(connection):
    probe, port, config, appearance = connection
    events = []
    probe.committed_footer_requested.connect(lambda *args: events.append(args))
    probe.set_footer_configuration(config, appearance)
    old = acknowledge(probe)
    probe.awaiting_footer_state = (probe.session_nonce, 1000000000)
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {probe.session_nonce} -".encode())
    press(probe, old)
    assert not events
    new = acknowledge(probe)
    assert new != old
    press(probe, new)
    assert len(events) == 1
    probe.close()
    port.opened = True
    probe.connected = True
    probe.session_nonce = "c" * 32
    probe.capabilities = frozenset({"footer-nav-v1", "footer-state-v1", "footer-revision-v1", "footer-mode-v1"})
    negotiate(probe)
    probe.sync_footer_navigation()
    press(probe, new)
    assert len(events) == 1
    assert acknowledge(probe) != new


def test_revisioned_probe_preserves_legacy_footer_for_old_firmware(connection):
    probe, _, config, appearance = connection
    probe.capabilities = frozenset({"footer-nav-v1"})
    legacy = []
    probe.footer_requested.connect(lambda *args: legacy.append(args))
    probe.set_footer_configuration(config, appearance)
    probe.handle_line(f"DREAMPAD/1 FOOTER_PRESS {probe.session_nonce} {'b' * 32} 1".encode())
    assert legacy == [("b" * 32, 1)]


def test_heartbeat_waits_for_matching_footer_state_before_accepting_events(connection):
    probe, _, config, appearance = connection
    events = []
    probe.committed_footer_requested.connect(lambda *args: events.append(args))
    probe.set_footer_configuration(config, appearance)
    revision = acknowledge(probe)
    probe.awaiting_footer_state = (probe.session_nonce, 1000000000)
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {'f' * 32} {revision}".encode())
    press(probe, revision)
    assert not events
    probe.handle_line(f"DREAMPAD/1 FOOTER_STATE {probe.session_nonce} {revision}".encode())
    assert events == [("b" * 32, 0)]
    press(probe, revision)
    assert events == [("b" * 32, 0), ("b" * 32, 0)]


def test_footer_state_timeout_invalidates_old_revision(connection):
    probe, _, config, appearance = connection
    events = []
    probe.committed_footer_requested.connect(lambda *args: events.append(args))
    probe.set_footer_configuration(config, appearance)
    old = acknowledge(probe)
    probe.capabilities_at = 10**12
    probe.awaiting_footer_state = (probe.session_nonce, 0)
    probe.poll()
    assert probe.pending_footer_transfer is not None
    press(probe, old)
    assert not events
    new = acknowledge(probe)
    assert new != old
    press(probe, new)
    assert events == [("b" * 32, 0)]


def test_capability_loss_invalidates_revision_even_if_capability_returns(connection):
    probe, _, config, appearance = connection
    events = []
    probe.committed_footer_requested.connect(lambda *args: events.append(args))
    probe.set_footer_configuration(config, appearance)
    old = acknowledge(probe)
    probe.capabilities = frozenset()
    probe.capabilities_changed.emit(probe.capabilities)
    probe.capabilities = frozenset({"footer-nav-v1", "footer-state-v1", "footer-revision-v1", "footer-mode-v1"})
    probe.capabilities_changed.emit(probe.capabilities)
    negotiate(probe)
    press(probe, old)
    assert not events
    probe.sync_footer_navigation()
    assert acknowledge(probe) != old


def test_stale_ack_and_unfinished_transfer_cannot_commit(connection):
    probe, _, config, appearance = connection
    events = []
    probe.committed_footer_requested.connect(lambda *args: events.append(args))
    probe.set_footer_configuration(config, appearance)
    revision = probe.pending_footer_transfer
    probe.handle_line(f"DREAMPAD/1 FOOTER_OK {probe.session_nonce} {revision}".encode())
    press(probe, revision)
    assert not events
    while probe.pending_footer_sequence is not None:
        probe.handle_line(
            f"DREAMPAD/1 FOOTER_NEXT {probe.session_nonce} {revision} {probe.pending_footer_sequence}".encode()
        )
    probe.handle_line(f"DREAMPAD/1 FOOTER_OK {'f' * 32} {revision}".encode())
    probe.handle_line(f"DREAMPAD/1 FOOTER_OK {probe.session_nonce} {'f' * 32}".encode())
    press(probe, revision)
    assert not events
    probe.handle_line(f"DREAMPAD/1 FOOTER_OK {probe.session_nonce} {revision}".encode())
    press(probe, revision)
    assert events == [("b" * 32, 0)]


def test_visual_only_edit_invalidates_old_revision(connection):
    probe, _, config, appearance = connection
    events = []
    probe.committed_footer_requested.connect(lambda *args: events.append(args))
    probe.set_footer_configuration(config, appearance)
    old = acknowledge(probe)
    probe.set_footer_configuration(config, (FooterButton("Changed", enabled=True), appearance[1]))
    press(probe, old)
    assert not events
    new = acknowledge(probe)
    assert new != old
    press(probe, new)
    assert events == [("b" * 32, 0)]


def test_prefetch_requires_committed_footer_and_all_safe_capabilities(connection):
    probe, port, config, appearance = connection
    page = Page("Page", ("button",) + (None,) * (PAGE_SIZE - 1))
    buttons = (Button("button", "Next"),)
    probe.capabilities |= {
        "page-v1", "grid-20-v1", "page-flow-v1", "icon-bulk-v1",
        "icon-cache-v2", "page-cache-v1", "page-prefetch-v1",
    }
    with pytest.raises(RuntimeError, match="footer"):
        probe.begin_prefetch(page, 0, 1, buttons)
    probe.set_footer_configuration(config, appearance)
    acknowledge(probe)
    probe.capabilities -= {"footer-revision-v1"}
    with pytest.raises(RuntimeError, match="capabilities"):
        probe.begin_prefetch(page, 0, 1, buttons)
    probe.capabilities |= {"footer-revision-v1"}
    probe.awaiting_footer_state = (probe.session_nonce, 1000000000)
    with pytest.raises(RuntimeError, match="footer"):
        probe.begin_prefetch(page, 0, 1, buttons)
    probe.awaiting_footer_state = None
    before = len(port.writes)
    probe.begin_prefetch(page, 0, 1, buttons)
    assert len(port.writes) == before + 1 and probe.prefetch_active
