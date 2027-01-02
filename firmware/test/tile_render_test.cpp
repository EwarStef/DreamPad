#include "../src/tile_render.hpp"

constexpr bool detects_visible_tile_changes()
{
    constexpr tile_render::State base{true, false, false, 0x123456, "Name"};
    return !tile_render::changed(base, base) &&
        tile_render::changed(base, {false, false, false, 0x123456, "Name"}) &&
        tile_render::changed(base, {true, true, false, 0x123456, "Name"}) &&
        tile_render::changed(base, {true, false, true, 0x123456, "Name"}) &&
        tile_render::changed(base, {true, false, false, 0x654321, "Name"}) &&
        tile_render::changed(base, {true, false, false, 0x123456, "Other"});
}
static_assert(detects_visible_tile_changes());

constexpr tile_render::State icon{true, true, false, 0x123456, "A"};
static_assert(!tile_render::grid_style_changed(icon, {true, true, false, 0xffffff, "B"}));
static_assert(tile_render::grid_style_changed(icon, {true, true, true, 0xffffff, "B"}));
static_assert(tile_render::grid_style_changed(icon, {true, false, false, 0x123456, "A"}));
static_assert(tile_render::grid_style_changed(icon, {false, false, false, 0, ""}));
