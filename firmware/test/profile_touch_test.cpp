#include "../src/profile_touch.hpp"

constexpr bool touch_requires_occupied_current_page_without_gesture()
{
    constexpr std::string_view first = "0123456789abcdef0123456789abcdef";
    constexpr std::string_view second = "abcdef0123456789abcdef0123456789";
    ProfileTouch touch;
    touch.press(first, 4, true);
    if (!touch.release(first, 4) || touch.release(first, 4)) return false;
    touch.press(first, 4, true);
    touch.cancel();
    if (touch.release(first, 4)) return false;
    touch.press(first, 4, true);
    if (touch.release(second, 4)) return false;
    touch.press(first, 4, true);
    if (touch.release(first, 5)) return false;
    touch.press(first, 4, false);
    if (touch.release(first, 4)) return false;
    touch.press(first, 32, true);
    if (touch.release(first, 32)) return false;
    touch.press("bad", 4, true);
    return !touch.release("bad", 4);
}

static_assert(touch_requires_occupied_current_page_without_gesture());
