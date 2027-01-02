#pragma once

#include <cstdint>

// Accumulates time spent in LVGL software draw functions (linked with --wrap).
// Timings include preemption by the LCD bounce-buffer interrupt.
namespace draw_profile {

enum Kind { fill, border, label, image, shadow, layer, kind_count };

struct Totals {
    int64_t us[kind_count]{};
    uint32_t calls[kind_count]{};
};

extern bool active;
extern Totals totals;

}
