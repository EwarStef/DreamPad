from dataclasses import replace

import pytest
from PySide6.QtTest import QTest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from dreampad.profiles import Button, PAGE_SIZE, Page
from dreampad.prefetch_probe import PrefetchProbe
from dreampad.prefetch_scheduler import PrefetchPlan, PrefetchScheduler, adjacent_targets
from test_device_probe import FakePort


@pytest.fixture
def setup():
    app = QApplication.instance() or QApplication([])
    port = FakePort()
    port.opened = True
    probe = PrefetchProbe(port=port)
    probe.connected = True
    probe.session_nonce = "a" * 32
    probe.capabilities = frozenset({
        "page-v1", "grid-20-v1", "page-flow-v1", "icon-bulk-v1",
        "icon-cache-v2", "page-cache-v1", "page-prefetch-v1",
    })
    pages = tuple(Page(f"Page {i}", ("button",) + (None,) * (PAGE_SIZE - 1)) for i in range(3))
    button = Button("button", "Save")
    targets = adjacent_targets(pages, 1, lambda _: (button,), lambda _: False)
    plan = PrefetchPlan("b" * 32, 1, targets)
    scheduler = PrefetchScheduler(probe, lambda _: True)
    yield scheduler, probe, port, plan
    scheduler.update_plan(None)
    probe.close()
    app.processEvents()


def reply(probe, command, suffix=""):
    return f"DREAMPAD/1 {command} {probe.session_nonce} {probe.pending_transfer[0]}{suffix}".encode("ascii")


def finish_hit(probe):
    probe.handle_line(reply(probe, "PAGE_HIT"))
    probe.handle_line(reply(probe, "PAGE_OK", f" {probe.pending_transfer[1]}"))


def finish_abort(probe):
    probe.handle_line(reply(probe, "PAGE_MISS"))
    assert probe.prefetch_abort_sent
    probe.handle_line(reply(probe, "PAGE_ABORTED"))


def finish_miss(probe):
    index = probe.pending_transfer[1]
    probe.handle_line(reply(probe, "PAGE_MISS"))
    while probe.expected_frame_ack is not None:
        probe.handle_line(reply(probe, "PAGE_NEXT", f" {probe.expected_frame_ack}"))
    assert not probe.pending_frames
    probe.handle_line(reply(probe, "PAGE_OK", f" {index}"))


def test_adjacent_selection_is_ordered_and_bounded():
    pages = tuple(Page(str(i), (None,) * PAGE_SIZE) for i in range(3))
    assert [t.index for t in adjacent_targets(pages, 1, lambda _: (), lambda i: i == 0)] == [2, 0]
    assert [t.index for t in adjacent_targets(pages, 0, lambda _: (), lambda _: False)] == [1]
    assert [t.index for t in adjacent_targets(pages, 2, lambda _: (), lambda _: False)] == [1]
    assert not adjacent_targets(pages[:1], 0, lambda _: (), lambda _: False)
    with pytest.raises(ValueError):
        adjacent_targets(pages, 3, lambda _: (), lambda _: False)


def test_scheduler_automatically_stages_each_adjacent_page(setup):
    scheduler, probe, port, plan = setup
    scheduler.update_plan(plan)
    QTest.qWait(150)
    assert probe.prefetch_active and probe.pending_transfer[1] == 2
    finish_hit(probe)
    QTest.qWait(150)
    assert probe.prefetch_active and probe.pending_transfer[1] == 0
    finish_hit(probe)
    assert len([frame for frame in port.writes if b" PAGE_PREFETCH " in frame]) == 2
    assert not probe.prefetch_active and not scheduler.timer.isActive()


@pytest.mark.parametrize("cancelled", [False, True])
def test_prefetch_ack_prevents_false_capability_expiry(setup, monkeypatch, cancelled):
    scheduler, probe, port, plan = setup
    clock = [10.0]
    monkeypatch.setattr("dreampad.prefetch_probe.time.monotonic", lambda: clock[0])
    probe.capabilities_at = 5.0
    errors = []
    scheduler.failed.connect(errors.append)
    scheduler.update_plan(plan)
    scheduler._pump()
    probe.handle_line(f"DREAMPAD/1 PAGE_OK {probe.session_nonce} {'f' * 32} 2".encode())
    assert probe.capabilities_at == 5.0
    if cancelled:
        probe.cancel_prefetch()
        finish_abort(probe)
    else:
        finish_hit(probe)
    assert probe.capabilities_at == 10.0
    probe.poll()
    assert probe.connected and port.isOpen()
    assert "page-prefetch-v1" in probe.capabilities
    assert not errors


def test_cache_misses_stage_revised_neighbors_after_synchronous_plan_change(setup):
    scheduler, probe, port, plan = setup
    revised = replace(
        plan,
        revision=2,
        targets=tuple(replace(target, buttons=(Button("button", "Edited"),)) for target in plan.targets),
    )
    finished = []

    def on_finished(cancelled):
        assert not cancelled
        finished.append(True)
        if len(finished) == 1:
            scheduler.update_plan(revised)

    probe.prefetch_finished.connect(on_finished)
    scheduler.update_plan(plan)
    for index in (2, 2, 0):
        scheduler._pump()
        assert probe.prefetch_active and probe.pending_transfer[1] == index
        finish_miss(probe)
    assert len(finished) == 3
    assert len([frame for frame in port.writes if b" PAGE_PREFETCH " in frame]) == 3
    assert not probe.prefetch_active and not scheduler.timer.isActive()


def test_busy_foreground_is_not_interrupted(setup):
    scheduler, probe, port, plan = setup
    probe.pending = "foreground"
    scheduler.update_plan(plan)
    scheduler._pump()
    assert not port.writes
    probe.pending = None
    scheduler._pump()
    assert probe.prefetch_active


def test_plan_change_cancels_stale_transfer_and_stages_new_revision(setup):
    scheduler, probe, port, plan = setup
    scheduler.update_plan(plan)
    scheduler._pump()
    next_plan = replace(plan, revision=2, targets=(replace(plan.targets[1], buttons=(Button("button", "New"),)),))
    scheduler.update_plan(next_plan)
    assert probe.prefetch_cancel_requested
    assert not any(b" PAGE_ABORT " in frame for frame in port.writes)
    finish_abort(probe)
    scheduler._pump()
    assert probe.prefetch_active and probe.pending_transfer[1] == 0
    assert b" PAGE_PREFETCH " in port.writes[-1]


def test_priority_waits_for_abort_and_discards_intermediate_plan(setup):
    scheduler, probe, port, plan = setup
    actions = []
    scheduler.update_plan(plan)
    scheduler._pump()
    scheduler.request_priority(lambda: actions.append("first"))
    scheduler.request_priority(lambda: actions.append("latest"))
    scheduler.update_plan(replace(plan, revision=2))
    assert not actions
    finish_abort(probe)
    assert actions == ["latest"]
    assert scheduler.plan is None and not scheduler.remaining
    assert not scheduler.timer.isActive()


def test_priority_waits_for_icon_blob_ack_and_matching_abort(setup, tmp_path):
    scheduler, probe, port, plan = setup
    image = QImage(72, 72, QImage.Format.Format_RGB32)
    image.fill(QColor("red"))
    assert image.save(str(tmp_path / "icon.png"))
    probe.icon_base = tmp_path
    probe.capabilities |= {"icon-raw-v1", "icon-fit-v1"}
    icon_button = Button("button", "", icon="icon.png")
    icon_plan = replace(plan, targets=(replace(plan.targets[0], buttons=(icon_button,)),))
    actions = []
    scheduler.update_plan(icon_plan)
    scheduler._pump()
    probe.handle_line(reply(probe, "PAGE_MISS"))
    probe.handle_line(reply(probe, "PAGE_NEXT", " 0"))
    probe.handle_line(reply(probe, "PAGE_NEXT", " 1 MISS"))
    assert port.writes[-1].startswith(b"DREAMPAD/1 ICON_BLOB ")
    sequence = probe.expected_frame_ack
    count = len(port.writes)
    scheduler.request_priority(lambda: actions.append("foreground"))
    assert len(port.writes) == count and not actions
    probe.handle_line(reply(probe, "PAGE_NEXT", f" {sequence}"))
    assert port.writes[-1].startswith(b"DREAMPAD/1 PAGE_ABORT ")
    probe.handle_line(f"DREAMPAD/1 PAGE_ABORTED {'f' * 32} {probe.pending_transfer[0]}".encode())
    assert not actions
    probe.handle_line(reply(probe, "PAGE_ABORTED"))
    assert actions == ["foreground"]


def test_disconnect_discards_waiting_action_and_reports_failure(setup):
    scheduler, probe, _, plan = setup
    errors, actions = [], []
    scheduler.failed.connect(errors.append)
    scheduler.update_plan(plan)
    scheduler._pump()
    scheduler.request_priority(lambda: actions.append(True))
    probe.close()
    assert not actions and not scheduler.timer.isActive()
    assert errors == ["Device disconnected before the priority request could run"]


def test_disconnect_during_background_prefetch_is_reported(setup):
    scheduler, probe, _, plan = setup
    errors = []
    scheduler.failed.connect(errors.append)
    scheduler.update_plan(plan)
    scheduler._pump()
    probe.close()
    assert errors == ["Prefetch stopped because the device disconnected or no longer supports it"]
    assert scheduler.plan is None and not scheduler.timer.isActive()


def test_prefetch_failure_does_not_retry_or_run_priority(setup):
    scheduler, probe, port, plan = setup
    errors, actions = [], []
    scheduler.failed.connect(errors.append)
    scheduler.update_plan(plan)
    scheduler._pump()
    scheduler.request_priority(lambda: actions.append(True))
    port.write_fails = True
    probe.handle_line(reply(probe, "PAGE_MISS"))
    assert errors == ["Cannot send prefetch cancellation: test error"]
    assert not actions and scheduler.plan is None and not scheduler.timer.isActive()


def test_stale_plan_is_rechecked_before_start_and_during_final_transfer(setup):
    scheduler, probe, port, plan = setup
    valid = [False]
    scheduler.is_current = lambda _: valid[0]
    scheduler.update_plan(plan)
    scheduler._pump()
    assert not port.writes and scheduler.plan is None

    valid[0] = True
    scheduler.update_plan(replace(plan, targets=(plan.targets[0],)))
    scheduler._pump()
    assert probe.prefetch_active and not scheduler.remaining
    valid[0] = False
    scheduler._pump()
    assert probe.prefetch_cancel_requested and scheduler.plan is None
    finish_abort(probe)
    assert not scheduler.timer.isActive()


def test_device_events_are_kept_in_order_while_prefetch_is_cancelled(setup):
    scheduler, probe, _, plan = setup
    actions = []
    scheduler.update_plan(plan)
    scheduler._pump()
    scheduler.request_event(lambda: actions.append("first"))
    scheduler.request_event(lambda: actions.append("second"))
    assert not actions
    finish_abort(probe)
    assert actions == ["first", "second"]


def test_events_wait_for_foreground_page_before_continuing(setup):
    scheduler, probe, _, plan = setup
    actions = []

    def navigate():
        actions.append("navigate")
        probe.pending_transfer = ("c" * 32, 0)

    scheduler.update_plan(plan)
    scheduler._pump()
    scheduler.request_event(navigate)
    scheduler.request_event(lambda: actions.append("next"))
    finish_abort(probe)
    assert actions == ["navigate"]
    probe.pending_transfer = None
    probe.page_sent.emit("Page sent")
    assert actions == ["navigate", "next"]


def test_device_events_are_discarded_with_error_on_disconnect(setup):
    scheduler, probe, _, plan = setup
    actions, errors = [], []
    scheduler.failed.connect(errors.append)
    scheduler.update_plan(plan)
    scheduler._pump()
    scheduler.request_event(lambda: actions.append(True))
    probe.close()
    assert not actions
    assert errors == ["Device disconnected before queued requests could run"]


def test_priority_navigation_runs_before_queued_events(setup):
    scheduler, probe, _, plan = setup
    actions = []
    scheduler.update_plan(plan)
    scheduler._pump()
    scheduler.request_event(lambda: actions.append("event"))
    scheduler.request_priority(lambda: actions.append("priority"))
    finish_abort(probe)
    assert actions == ["priority", "event"]


def test_event_queue_overflow_is_reported_without_discarding_accepted_events(setup):
    scheduler, probe, _, plan = setup
    actions, errors = [], []
    scheduler.failed.connect(errors.append)
    scheduler.update_plan(plan)
    scheduler._pump()
    for index in range(33):
        scheduler.request_event(lambda index=index: actions.append(index))
    assert errors == ["Device request queue is full; request ignored"]
    finish_abort(probe)
    assert actions == list(range(32))


def test_foreground_failure_discards_queued_events_and_reports_error(setup):
    scheduler, probe, _, plan = setup
    actions, errors = [], []
    scheduler.failed.connect(errors.append)

    def navigate():
        actions.append("navigate")
        probe.pending_transfer = ("c" * 32, 0)

    scheduler.update_plan(plan)
    scheduler._pump()
    scheduler.request_event(navigate)
    scheduler.request_event(lambda: actions.append("next"))
    finish_abort(probe)
    probe.pending_transfer = None
    probe.page_send_error.emit("page failed")
    assert actions == ["navigate"]
    assert errors == ["Device page transfer failed before queued requests could run: page failed"]


def test_synchronous_navigation_failure_discards_remaining_events(setup):
    scheduler, probe, _, plan = setup
    actions, errors = [], []
    scheduler.failed.connect(errors.append)
    scheduler.update_plan(plan)
    scheduler._pump()
    scheduler.request_event(lambda: probe.page_send_error.emit("cannot prepare page"))
    scheduler.request_event(lambda: actions.append("next"))
    finish_abort(probe)
    assert not actions
    assert errors == [
        "Device page transfer failed before queued requests could run: cannot prepare page"
    ]


def test_priority_waits_for_foreground_transfer_started_by_queued_event(setup):
    scheduler, probe, _, plan = setup
    actions = []

    def navigate():
        actions.append("navigate")
        probe.pending_transfer = ("c" * 32, 0)

    scheduler.update_plan(plan)
    scheduler._pump()
    scheduler.request_event(navigate)
    scheduler.request_event(lambda: actions.append("event"))
    finish_abort(probe)
    scheduler.request_priority(lambda: actions.append("priority"))
    assert actions == ["navigate"]
    probe.pending_transfer = None
    probe.page_sent.emit("Page sent")
    assert actions == ["navigate", "priority", "event"]
