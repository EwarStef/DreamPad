#pragma once

#include <cstdint>
#include <string_view>

namespace tile_render {
struct State {
    bool occupied;
    bool icon;
    bool clock;
    uint32_t color;
    std::string_view label;
};

constexpr bool changed(const State& old_state, const State& new_state)
{
    return old_state.occupied != new_state.occupied || old_state.icon != new_state.icon ||
        old_state.clock != new_state.clock || old_state.color != new_state.color ||
        old_state.label != new_state.label;
}

constexpr bool grid_style_changed(const State& before, const State& after)
{
    // An occupied icon tile has a transparent background and a hidden label.
    // Pixel changes are invalidated separately, even if its styling is unchanged.
    if (before.occupied && after.occupied && before.icon && after.icon)
        return before.clock != after.clock;
    return changed(before, after);
}
}
