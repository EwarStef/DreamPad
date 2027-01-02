#include "../src/navigation_timing.hpp"

constexpr bool bounce_timing_tracks_a_complete_source_transition()
{
    uint8_t first{}, second{};
    navigation_timing::BounceSwitch timing;
    timing.request(&first, 100);
    timing.copied_at(&first, 1, 110);
    timing.vsync_at(120);
    timing.entered(&second, 1, 130);
    if (timing.activation() != -1 || timing.copied() != -1 || timing.vsync() != -1) return false;
    timing.entered(&first, 10, 140);
    timing.copied_at(&first, 9, 145);
    timing.copied_at(&second, 11, 146);
    if (timing.copied() != -1) return false;
    timing.copied_at(&first, 11, 150);
    timing.vsync_at(160);
    timing.entered(&first, 12, 170);
    timing.copied_at(&first, 13, 180);
    timing.vsync_at(190);
    if (timing.requested() != 100 || timing.activation() != 140 ||
        timing.copied() != 150 || timing.vsync() != 160) return false;
    timing.request(&second, 200);
    return timing.requested() == 200 && timing.activation() == -1 &&
           timing.copied() == -1 && timing.vsync() == -1;
}

static_assert(bounce_timing_tracks_a_complete_source_transition());

constexpr bool navigation_timing_tracks_one_gesture()
{
    navigation_timing::Trace trace;
    trace.begin("next", 10);
    if (trace.active) return false;
    trace.touch(true, 100);
    trace.lvgl_pressed_at(105);
    trace.touch(false, 130);
    trace.clicked_at(135);
    trace.begin("next", 140, 2);
    trace.tx_started_at(141);
    trace.sent_at(true, 150);
    trace.response_at(170);
    trace.response_at(180);
    trace.cache_lookup_started_at(171);
    trace.cache_decided_at(false, 175);
    trace.first_page_frame_at(190);
    trace.commit_at(200, 2);
    trace.refresh = 220;
    trace.ready_at(260);
    if (!trace.active || trace.press != 100 || trace.lvgl_pressed != 105 || trace.release != 130 ||
        trace.clicked != 135 || trace.request != 140 || trace.tx_start != 141 || trace.sent != 150 ||
        trace.response != 170 || trace.cache_lookup_start != 171 || trace.cache_lookup_end != 175 ||
        trace.cache_hit || trace.first_page_frame != 190 || trace.commit != 200 || trace.ready != 260) return false;
    trace.source_requested = 240;
    trace.touch(true, 300);
    return !trace.active && trace.press == 300 && trace.irq == -1 && trace.release == -1 &&
           trace.clicked == -1 && trace.response == -1 && trace.source_requested == -1;
}

constexpr bool navigation_timing_discards_failed_or_old_requests()
{
    navigation_timing::Trace trace;
    trace.touch(true, 100);
    trace.begin("footer", 200);
    trace.sent_at(false, 210);
    trace.response_at(220);
    trace.commit_at(230, 0);
    if (trace.active || trace.response != -1 || trace.commit != -1) return false;
    trace.touch(false, 250);
    trace.begin("home", 5000101);
    return !trace.active;
}

constexpr bool navigation_timing_rejects_unrelated_or_late_responses()
{
    navigation_timing::Trace trace;
    trace.touch(true, 100);
    trace.begin("next", 200, 2);
    trace.sent_at(true, 210);
    trace.response_at(220);
    trace.commit_at(230, 3);
    if (trace.active || trace.commit != -1) return false;
    trace.touch(false, 240);
    trace.touch(true, 300);
    trace.begin("next", 400, 2);
    trace.sent_at(true, 410);
    trace.response_at(10000411);
    return !trace.active && trace.response == -1;
}

constexpr bool navigation_timing_tracks_cache_hit_and_irq()
{
    navigation_timing::Trace trace;
    trace.touch(true, 110, 100);
    trace.lvgl_pressed_at(120);
    trace.touch(false, 130);
    trace.clicked_at(140);
    trace.begin("next", 150, 3);
    trace.tx_started_at(151);
    trace.sent_at(true, 160);
    trace.response_at(200);
    trace.cache_lookup_started_at(200);
    trace.cache_decided_at(true, 210);
    trace.commit_at(210, 3);
    trace.setup = 215;
    trace.refresh = 220;
    trace.ready_at(230);
    return trace.irq == 100 && trace.press == 110 && trace.lvgl_pressed == 120 &&
           trace.clicked == 140 && trace.cache_decided && trace.cache_hit &&
           trace.cache_lookup_end == 210 && trace.commit == 210 && trace.ready == 230;
}

constexpr bool navigation_timing_tracks_cached_frame_preview()
{
    navigation_timing::Trace trace;
    trace.touch(true, 100);
    trace.begin("next", 150, 1);
    trace.sent_at(true, 160);
    trace.frame_preview_requested_at(170);
    if (trace.frame_preview_requested || std::string_view(trace.path) != "normal") return false;
    trace.response_at(180);
    trace.frame_preview_requested_at(190);
    trace.commit_at(220, 1);
    if (!trace.frame_preview_requested || std::string_view(trace.path) != "frame-cache" ||
        trace.commit != 220) return false;
    trace.touch(false, 230);
    trace.touch(true, 240);
    return !trace.frame_preview_requested && std::string_view(trace.path) == "normal";
}

constexpr bool navigation_timing_distinguishes_staged_presentation()
{
    navigation_timing::Trace trace;
    trace.touch(true, 100);
    trace.begin("next", 150, 1);
    trace.sent_at(true, 160);
    trace.staged_prepared = 180;
    trace.response_at(200);
    trace.commit_at(210, 1);
    trace.staged_presented_at(220);
    if (std::string_view(trace.path) != "staged" || trace.staged_prepared != 180 ||
        trace.staged_presented != 220 || trace.ready != -1) return false;
    trace.touch(false, 230);
    trace.touch(true, 240);
    trace.staged_presented_at(250);
    return std::string_view(trace.path) == "normal" && trace.staged_prepared == -1 &&
           trace.staged_presented == -1;
}

constexpr bool navigation_timing_distinguishes_bitmap_hit()
{
    navigation_timing::Trace trace;
    trace.touch(true, 100);
    trace.begin("next", 150, 1);
    trace.sent_at(true, 160);
    trace.response_at(200);
    trace.cache_lookup_started_at(200);
    trace.cache_decided_at(true, 201);
    trace.commit_at(202, 1);
    trace.swap = 210;
    trace.wait_start = 211;
    trace.vsync1 = 220;
    trace.vsync2 = 230;
    trace.bitmap_presented_at(231);
    return std::string_view(trace.path) == "bitmap" && trace.cache_hit &&
           trace.cache_lookup_end == 201 && trace.commit == 202 && trace.swap == 210 &&
           trace.wait_start == 211 && trace.vsync1 == 220 && trace.vsync2 == 230 &&
           trace.staged_presented == 231 && trace.ready == -1;
}

static_assert(navigation_timing_tracks_one_gesture());
static_assert(navigation_timing_discards_failed_or_old_requests());
static_assert(navigation_timing_rejects_unrelated_or_late_responses());
static_assert(navigation_timing_tracks_cache_hit_and_irq());
static_assert(navigation_timing_tracks_cached_frame_preview());
static_assert(navigation_timing_distinguishes_staged_presentation());
static_assert(navigation_timing_distinguishes_bitmap_hit());

constexpr bool navigation_timing_distinguishes_local_bitmap()
{
    navigation_timing::Trace trace;
    trace.touch(true, 100);
    trace.begin_local_bitmap(150, 2);
    trace.local_bitmap_commit_at(160, 2);
    trace.swap = 170;
    trace.local_bitmap_presented_at(180);
    return std::string_view(trace.path) == "bitmap-local" && trace.commit == 160 &&
           trace.swap == 170 && trace.staged_presented == 180 && trace.sent == -1 &&
           trace.response == -1 && trace.ready == -1;
}

static_assert(navigation_timing_distinguishes_local_bitmap());

constexpr bool navigation_timing_measures_local_handler_waits()
{
    navigation_timing::Trace trace;
    trace.touch(true, 100);
    trace.begin_local_bitmap(150, 2);
    trace.local_wait_started_at(160);
    trace.local_wait_finished_at(175);
    trace.local_wait_started_at(180);
    trace.local_wait_finished_at(200);
    trace.local_handler_returned_at(210);
    trace.local_wait_started_at(220);
    trace.local_wait_finished_at(230);
    if (trace.local_handler_return != 210 || trace.local_wait_us != 35 ||
        trace.local_wait_count != 2 || trace.local_wait_started != -1) return false;
    trace.touch(false, 240);
    trace.touch(true, 250);
    return !trace.local_bitmap_requested && trace.local_handler_return == -1 &&
           trace.local_wait_us == -1 && trace.local_wait_count == 0 &&
           trace.bitmap_pixels_start == -1 && trace.bitmap_pixels_end == -1 &&
           trace.bitmap_switch_start == -1;
}

constexpr bool navigation_timing_ignores_nonlocal_or_invalid_waits()
{
    navigation_timing::Trace trace;
    trace.touch(true, 100);
    trace.begin("next", 150, 2);
    trace.local_wait_started_at(160);
    trace.local_wait_finished_at(170);
    trace.local_handler_returned_at(180);
    if (trace.local_handler_return != -1 || trace.local_wait_us != -1 ||
        trace.local_wait_count != 0) return false;
    trace.touch(false, 190);
    trace.touch(true, 200);
    trace.begin_local_bitmap(250, 2);
    trace.local_wait_started_at(240);
    trace.local_wait_finished_at(260);
    return trace.local_wait_us == 0 && trace.local_wait_count == 0;
}

static_assert(navigation_timing_measures_local_handler_waits());
static_assert(navigation_timing_ignores_nonlocal_or_invalid_waits());

constexpr bool navigation_timing_tracks_local_cached_page()
{
    navigation_timing::Trace trace;
    trace.touch(true, 100, 90);
    trace.touch(false, 120);
    trace.clicked_at(130);
    trace.begin_local_cache("footer0", 135);
    trace.local_restore_started_at(140);
    trace.local_restore_finished_at(160);
    trace.local_cache_commit_at(170, 3);
    trace.setup = 180;
    trace.local_event_sent_at(false, 185);
    trace.local_event_sent_at(true, 190);
    trace.local_event_sent_at(true, 200);
    trace.refresh = 210;
    trace.ready_at(300);
    trace.local_acknowledged_at(320);
    return trace.active && std::string_view(trace.path) == "cache-local" &&
           std::string_view(trace.kind) == "footer0" && trace.clicked == 130 &&
           trace.request == 135 && trace.local_restore_start == 140 && trace.local_restore_end == 160 &&
           trace.commit == 170 && trace.setup == 180 && trace.local_event_sent == 190 &&
           trace.ready == 300 && trace.local_ack == 320 && trace.local_reject == -1 &&
           trace.local_timeout == -1 && trace.sent == -1 && trace.response == -1 &&
           trace.committed_page == 3;
}

constexpr bool navigation_timing_cancels_failed_local_restore()
{
    navigation_timing::Trace trace;
    trace.touch(true, 100);
    trace.touch(false, 120);
    trace.clicked_at(130);
    trace.begin_local_cache("next", 140, 2);
    trace.local_restore_started_at(150);
    trace.local_restore_finished_at(160);
    trace.cancel_local_cache();
    trace.begin("next", 170, 2);
    trace.sent_at(true, 180);
    trace.response_at(190);
    trace.commit_at(200, 2);
    return trace.active && std::string_view(trace.path) == "normal" && trace.clicked == 130 &&
           trace.request == 170 && trace.local_restore_start == -1 && trace.local_restore_end == -1 &&
           trace.local_event_sent == -1 && trace.local_ack == -1 && trace.commit == 200;
}

constexpr bool navigation_timing_records_local_failure_and_ignores_nonlocal_events()
{
    navigation_timing::Trace trace;
    trace.touch(true, 100);
    trace.begin("next", 110);
    trace.local_acknowledged_at(120);
    trace.local_rejected_at(120);
    trace.local_timed_out_at(120);
    if (trace.local_ack != -1 || trace.local_reject != -1 || trace.local_timeout != -1) return false;
    trace.begin_local_cache("tile", 130);
    trace.local_restore_started_at(140);
    trace.local_restore_finished_at(150);
    trace.local_cache_commit_at(160, 1);
    trace.local_rejected_at(170);
    trace.local_timed_out_at(180);
    return trace.local_reject == 170 && trace.local_timeout == 180;
}

static_assert(navigation_timing_tracks_local_cached_page());
static_assert(navigation_timing_cancels_failed_local_restore());
static_assert(navigation_timing_records_local_failure_and_ignores_nonlocal_events());
