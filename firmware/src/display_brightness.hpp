#pragma once

#include <string_view>

namespace display_brightness {
constexpr unsigned minimum = 20;
constexpr unsigned maximum = 100;
constexpr unsigned step = 10;

constexpr bool parse(std::string_view line, std::string_view nonce, unsigned& result)
{
    constexpr std::string_view prefix = "DREAMPAD/1 DISPLAY_BRIGHTNESS ";
    if (!line.starts_with(prefix)) return false;
    line.remove_prefix(prefix.size());
    if (!line.starts_with(nonce) || line.size() <= nonce.size() ||
        line[nonce.size()] != ' ') return false;
    line.remove_prefix(nonce.size() + 1);
    if (line.empty() || line.size() > 3) return false;
    unsigned value = 0;
    for (char ch : line) {
        if (ch < '0' || ch > '9') return false;
        value = value * 10 + static_cast<unsigned>(ch - '0');
    }
    if (value < minimum || value > maximum) return false;
    result = value;
    return true;
}

constexpr unsigned opacity(unsigned brightness) { return (100 - brightness) * 255 / 100; }

constexpr unsigned adjust(unsigned value, bool increase)
{
    if (value < minimum) value = minimum;
    if (value > maximum) value = maximum;
    if (increase) return value > maximum - step ? maximum : value + step;
    return value < minimum + step ? minimum : value - step;
}
}
