#include "../src/memory_trace.hpp"

constexpr bool memory_trace_test()
{
    MemoryTrace trace;
    trace.set_icon_cache_blocks(123);
    trace.startup(0, {"before", 1, {100, 90, 80, 70}, {}});
    trace.startup(3, {"ready", 2, {}, {50, 40, 30, 20}, {true, 128, 40, 32, 90, 20}});
    for (std::size_t i = 0; i < MemoryTrace::activity_capacity + 3; ++i)
        trace.activity({"page", i, {}, {}});
    return trace.icon_cache_blocks() == 123 && trace.startup_at(0).psram.free == 90 &&
           trace.startup_at(3).internal.largest_free == 20 &&
           !trace.startup_at(0).lvgl.measured &&
           trace.startup_at(3).lvgl.measured &&
           trace.startup_at(3).lvgl.free == 40 &&
           trace.startup_at(3).lvgl.maximum_used == 90 &&
           trace.activity_count() == MemoryTrace::activity_capacity &&
           trace.overwritten() == 3 &&
           trace.activity_at(0).time_us == 3 &&
           trace.activity_at(MemoryTrace::activity_capacity - 1).time_us == MemoryTrace::activity_capacity + 2;
}

static_assert(memory_trace_test());
