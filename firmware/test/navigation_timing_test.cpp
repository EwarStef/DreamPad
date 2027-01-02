#include "../src/navigation_timing.hpp"

constexpr bool navigation_timing_tracks_one_gesture()
{
    navigation_timing::Trace trace;
    trace.begin("next", 10);
    if (trace.active) return false;
    trace.touch(true, 100);
    trace.touch(false, 130);
    trace.begin("next", 140, 2);
    trace.sent_at(true, 150);
    trace.response_at(170);
    trace.response_at(180);
    trace.commit_at(200, 2);
    if (!trace.active || trace.press != 100 || trace.release != 130 || trace.request != 140 ||
        trace.sent != 150 || trace.response != 170 || trace.commit != 200) return false;
    trace.touch(true, 300);
    return !trace.active && trace.press == 300 && trace.release == -1 && trace.response == -1;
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

static_assert(navigation_timing_tracks_one_gesture());
static_assert(navigation_timing_discards_failed_or_old_requests());
static_assert(navigation_timing_rejects_unrelated_or_late_responses());
