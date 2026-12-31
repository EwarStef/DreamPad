#include "../src/display_brightness.hpp"

constexpr bool brightness_frames_are_validated()
{
    constexpr auto nonce = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    unsigned value = 0;
    if (!display_brightness::parse("DREAMPAD/1 DISPLAY_BRIGHTNESS aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 20",
                                   nonce, value) || value != 20) return false;
    if (!display_brightness::parse("DREAMPAD/1 DISPLAY_BRIGHTNESS aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 100",
                                   nonce, value) || value != 100) return false;
    if (display_brightness::parse("DREAMPAD/1 DISPLAY_BRIGHTNESS aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 19",
                                  nonce, value)) return false;
    if (display_brightness::parse("DREAMPAD/1 DISPLAY_BRIGHTNESS aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 101",
                                  nonce, value)) return false;
    return !display_brightness::parse("DREAMPAD/1 DISPLAY_BRIGHTNESS bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 50",
                                      nonce, value);
}
static_assert(brightness_frames_are_validated());
static_assert(display_brightness::opacity(100) == 0);
static_assert(display_brightness::opacity(20) == 204);

constexpr bool buttons_adjust_and_clamp_brightness()
{
    return display_brightness::adjust(58, false) == 48 &&
        display_brightness::adjust(58, true) == 68 &&
        display_brightness::adjust(25, false) == 20 &&
        display_brightness::adjust(95, true) == 100 &&
        display_brightness::adjust(20, false) == 20 &&
        display_brightness::adjust(100, true) == 100;
}
static_assert(buttons_adjust_and_clamp_brightness());
