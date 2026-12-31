import pytest
from PySide6.QtWidgets import QApplication

from dreampad.profiles import Button, PAGE_SIZE, Page
from dreampad.prefetch_probe import PrefetchProbe
from test_device_probe import FakePort


@pytest.fixture
def probe():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    result = PrefetchProbe(port=port)
    result.connected = True
    result.session_nonce = "a" * 32
    result.capabilities = frozenset({
        "page-v1", "grid-20-v1", "page-flow-v1", "icon-bulk-v1",
        "icon-cache-v2", "page-cache-v1", "page-prefetch-v1",
    })
    page = Page("Page", ("button",) + (None,) * (PAGE_SIZE - 1))
    result.begin_prefetch(page, 0, 1, (Button("button", "Save"),))
    yield result, port, page
    result.close()
    app.processEvents()


def reply(probe, command, suffix=""):
    return f"DREAMPAD/1 {command} {probe.session_nonce} {probe.pending_transfer[0]}{suffix}".encode("ascii")


def test_revisioned_footer_events_require_valid_session_and_tokens(probe):
    p, port, _ = probe
    p.capabilities |= {"footer-nav-v1", "footer-revision-v1"}
    events, legacy = [], []
    p.footer_revision_requested.connect(lambda *args: events.append(args))
    p.footer_requested.connect(lambda *args: legacy.append(args))
    page, revision = "b" * 32, "c" * 32
    p.handle_line(f"DREAMPAD/1 FOOTER_PRESS_V2 {'f' * 32} {page} {revision} 0".encode())
    p.handle_line(f"DREAMPAD/1 FOOTER_PRESS_V2 {p.session_nonce} {page} invalid 0".encode())
    p.handle_line(f"DREAMPAD/1 FOOTER_PRESS_V2 {p.session_nonce} {page} {revision} 2".encode())
    p.handle_line(f"DREAMPAD/1 FOOTER_PRESS {p.session_nonce} {page} 0".encode())
    assert not events and not legacy
    p.handle_line(f"DREAMPAD/1 FOOTER_PRESS_V2 {p.session_nonce} {page} {revision} 0".encode())
    assert events == [(page, revision, 0)]
    port.opened = False
    p.handle_line(f"DREAMPAD/1 FOOTER_PRESS_V2 {p.session_nonce} {page} {revision} 0".encode())
    assert len(events) == 1


def test_cancel_before_cache_miss_ack_waits_and_ignores_stale_abort(probe):
    p, port, _ = probe
    ready = []
    p.priority_ready.connect(lambda: ready.append(True))
    p.cancel_prefetch()
    assert len(port.writes) == 1
    p.handle_line(reply(p, "PAGE_MISS"))
    assert b" PAGE_ABORT " in port.writes[-1]
    assert not any(b" PAGE_BEGIN " in frame for frame in port.writes)
    p.handle_line(f"DREAMPAD/1 PAGE_ABORTED {'a' * 32} {'f' * 32}".encode())
    assert not ready and p.pending_transfer is not None
    p.handle_line(reply(p, "PAGE_ABORTED"))
    assert ready == [True] and p.pending_transfer is None and not p.prefetch_active


def test_cancel_waits_for_current_frame_ack_before_abort(probe):
    p, port, _ = probe
    p.handle_line(reply(p, "PAGE_MISS"))
    assert b" PAGE_BEGIN " in port.writes[-1]
    p.cancel_prefetch()
    assert b" PAGE_BEGIN " in port.writes[-1]
    p.handle_line(reply(p, "PAGE_NEXT", " 9"))
    assert b" PAGE_BEGIN " in port.writes[-1]
    p.handle_line(reply(p, "PAGE_NEXT", " 0"))
    assert b" PAGE_ABORT " in port.writes[-1]


def test_cancel_cache_hit_waits_for_completion_without_display_signal(probe):
    p, port, _ = probe
    ready, displayed = [], []
    p.priority_ready.connect(lambda: ready.append(True))
    p.page_sent.connect(displayed.append)
    p.cancel_prefetch()
    p.handle_line(reply(p, "PAGE_HIT"))
    assert len(port.writes) == 1 and not ready
    p.handle_line(reply(p, "PAGE_OK", " 0"))
    assert ready == [True] and not displayed and p.pending_transfer is None


def test_disconnect_drops_cancellation_without_priority_signal(probe):
    p, _, _ = probe
    ready = []
    p.priority_ready.connect(lambda: ready.append(True))
    p.cancel_prefetch()
    p.close()
    assert not ready and not p.prefetch_active and p.pending_transfer is None


def test_timeout_reports_failure_without_releasing_navigation(probe):
    p, _, _ = probe
    failures, ready = [], []
    p.prefetch_failed.connect(failures.append)
    p.priority_ready.connect(lambda: ready.append(True))
    p.cancel_prefetch()
    p.transfer_deadline = 0
    p.poll()
    assert failures and not ready and not p.prefetch_active


def test_cache_store_failure_reports_error_and_clears_transfer(probe):
    p, _, _ = probe
    failures = []
    p.prefetch_failed.connect(failures.append)
    p.handle_line(reply(p, "PAGE_ERROR", " cache-unavailable"))
    assert failures == ["Page prefetch failed: device could not store the page in cache."]
    assert not p.prefetch_active and p.pending_transfer is None and not p.pending_page_cache


def test_abort_write_failure_disconnects_and_reports_without_releasing_navigation(probe):
    p, port, _ = probe
    failures, ready = [], []
    p.prefetch_failed.connect(failures.append)
    p.priority_ready.connect(lambda: ready.append(True))
    p.cancel_prefetch()
    port.write_fails = True
    p.handle_line(reply(p, "PAGE_MISS"))
    assert failures == ["Cannot send prefetch cancellation: test error"]
    assert not ready and not port.isOpen() and p.pending_transfer is None


def test_prefetch_request_write_failure_is_reported(probe):
    p, port, page = probe
    p.close()
    port.opened = True
    port.write_fails = True
    p.connected = True
    p.session_nonce = "a" * 32
    p.capabilities = frozenset({
        "page-v1", "grid-20-v1", "page-flow-v1", "icon-bulk-v1",
        "icon-cache-v2", "page-cache-v1", "page-prefetch-v1",
    })
    failures, ready = [], []
    p.prefetch_failed.connect(failures.append)
    p.priority_ready.connect(lambda: ready.append(True))
    with pytest.raises(RuntimeError, match="Prefetch could not be started"):
        p.begin_prefetch(page, 0, 1, (Button("button", "Save"),))
    assert failures == ["Cannot send prefetch request: test error"]
    assert not ready and not port.isOpen() and p.pending_transfer is None


def test_cancel_after_final_frame_waits_for_matching_completion(probe):
    p, port, _ = probe
    ready, displayed = [], []
    p.priority_ready.connect(lambda: ready.append(True))
    p.page_sent.connect(displayed.append)
    p.handle_line(reply(p, "PAGE_MISS"))
    while p.expected_frame_ack is not None:
        p.handle_line(reply(p, "PAGE_NEXT", f" {p.expected_frame_ack}"))
    assert not p.pending_frames
    p.cancel_prefetch()
    assert not any(b" PAGE_ABORT " in frame for frame in port.writes)
    p.handle_line(f"DREAMPAD/1 PAGE_OK {'f' * 32} {p.pending_transfer[0]} 0".encode())
    assert not ready
    p.handle_line(reply(p, "PAGE_OK", " 1"))
    assert not ready
    p.handle_line(reply(p, "PAGE_OK", " 0"))
    assert ready == [True] and not displayed and p.pending_transfer is None


def test_stale_frame_ack_does_not_trigger_abort(probe):
    p, port, _ = probe
    p.handle_line(reply(p, "PAGE_MISS"))
    p.cancel_prefetch()
    nonce, transfer = p.session_nonce, p.pending_transfer[0]
    p.handle_line(f"DREAMPAD/1 PAGE_NEXT {'f' * 32} {transfer} 0".encode())
    p.handle_line(f"DREAMPAD/1 PAGE_NEXT {nonce} {'f' * 32} 0".encode())
    assert not any(b" PAGE_ABORT " in frame for frame in port.writes)
    p.handle_line(reply(p, "PAGE_NEXT", " 0"))
    assert b" PAGE_ABORT " in port.writes[-1]
