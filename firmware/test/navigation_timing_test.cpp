#include "../src/navigation_timing.hpp"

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
    trace.touch(true, 300);
    return !trace.active && trace.press == 300 && trace.irq == -1 && trace.release == -1 &&
           trace.clicked == -1 && trace.response == -1;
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

static_assert(navigation_timing_tracks_one_gesture());
static_assert(navigation_timing_discards_failed_or_old_requests());
static_assert(navigation_timing_rejects_unrelated_or_late_responses());
static_assert(navigation_timing_tracks_cache_hit_and_irq());
