#include "draw_profile.hpp"

#include "esp_timer.h"
#include "lvgl.h"
#include "src/draw/sw/lv_draw_sw.h"

namespace draw_profile {

bool active = false;
Totals totals{};

namespace {

template <typename Draw> void measure(Kind kind, Draw draw)
{
    if (!active) {
        draw();
        return;
    }
    const auto started = esp_timer_get_time();
    draw();
    totals.us[kind] += esp_timer_get_time() - started;
    ++totals.calls[kind];
}

}
}

extern "C" {

void __real_lv_draw_sw_fill(lv_draw_unit_t*, lv_draw_fill_dsc_t*, const lv_area_t*);
void __real_lv_draw_sw_border(lv_draw_unit_t*, const lv_draw_border_dsc_t*, const lv_area_t*);
void __real_lv_draw_sw_label(lv_draw_unit_t*, const lv_draw_label_dsc_t*, const lv_area_t*);
void __real_lv_draw_sw_image(lv_draw_unit_t*, const lv_draw_image_dsc_t*, const lv_area_t*);
void __real_lv_draw_sw_box_shadow(lv_draw_unit_t*, const lv_draw_box_shadow_dsc_t*, const lv_area_t*);
void __real_lv_draw_sw_layer(lv_draw_unit_t*, const lv_draw_image_dsc_t*, const lv_area_t*);

void __wrap_lv_draw_sw_fill(lv_draw_unit_t* unit, lv_draw_fill_dsc_t* dsc, const lv_area_t* coords)
{
    draw_profile::measure(draw_profile::fill, [&] { __real_lv_draw_sw_fill(unit, dsc, coords); });
}

void __wrap_lv_draw_sw_border(lv_draw_unit_t* unit, const lv_draw_border_dsc_t* dsc, const lv_area_t* coords)
{
    draw_profile::measure(draw_profile::border, [&] { __real_lv_draw_sw_border(unit, dsc, coords); });
}

void __wrap_lv_draw_sw_label(lv_draw_unit_t* unit, const lv_draw_label_dsc_t* dsc, const lv_area_t* coords)
{
    draw_profile::measure(draw_profile::label, [&] { __real_lv_draw_sw_label(unit, dsc, coords); });
}

void __wrap_lv_draw_sw_image(lv_draw_unit_t* unit, const lv_draw_image_dsc_t* dsc, const lv_area_t* coords)
{
    draw_profile::measure(draw_profile::image, [&] { __real_lv_draw_sw_image(unit, dsc, coords); });
}

void __wrap_lv_draw_sw_box_shadow(lv_draw_unit_t* unit, const lv_draw_box_shadow_dsc_t* dsc, const lv_area_t* coords)
{
    draw_profile::measure(draw_profile::shadow, [&] { __real_lv_draw_sw_box_shadow(unit, dsc, coords); });
}

void __wrap_lv_draw_sw_layer(lv_draw_unit_t* unit, const lv_draw_image_dsc_t* dsc, const lv_area_t* coords)
{
    draw_profile::measure(draw_profile::layer, [&] { __real_lv_draw_sw_layer(unit, dsc, coords); });
}

}
