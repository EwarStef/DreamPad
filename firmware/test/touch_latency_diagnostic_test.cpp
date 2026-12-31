#include "../src/touch_latency_diagnostic.hpp"

constexpr bool touch_latency_tracks_incomplete_gestures()
{
    touch_latency_diagnostic::Monitor monitor;
    monitor.sample(100, true, 5);
    if (!monitor.active() || !monitor.down() || monitor.measurement().detected != 100) return false;
    monitor.sample(120, false, 5);
    if (!monitor.active() || monitor.down()) return false;
    monitor.sample(130, true, 6);
    return monitor.active() && monitor.down() &&
           monitor.measurement().detected == 130 && monitor.measurement().read_duration == 6;
}

static_assert(touch_latency_tracks_incomplete_gestures());
