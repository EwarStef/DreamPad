#pragma once

#include <string_view>

namespace header_clock {
constexpr bool parse(std::string_view line, std::string_view nonce, unsigned& result)
{
    constexpr std::string_view prefix = "DREAMPAD/1 HEADER_CLOCK_SIZE ";
    if (nonce.empty() || !line.starts_with(prefix)) return false;
    line.remove_prefix(prefix.size());
    if (!line.starts_with(nonce) || line.size() <= nonce.size() ||
        line[nonce.size()] != ' ') return false;
    line.remove_prefix(nonce.size() + 1);
    if (line == "50") result = 50;
    else if (line == "75") result = 75;
    else if (line == "100") result = 100;
    else return false;
    return true;
}

constexpr int centered_y(int button_y, int button_height, int glyph_top, int glyph_bottom)
{
    return button_y + (button_height - (glyph_bottom - glyph_top)) / 2 - glyph_top;
}
}
