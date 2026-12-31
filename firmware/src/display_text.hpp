#pragma once

#include <cstddef>
#include <cstdint>
#include <string_view>

namespace dreampad {
constexpr bool valid_display_text(std::string_view value)
{
    for (std::size_t i = 0; i < value.size();) {
        const auto first = static_cast<uint8_t>(value[i]);
        if (first < 0x80) {
            if (first < 0x20 || first == 0x7f) return false;
            ++i;
            continue;
        }
        std::size_t width = 0;
        uint32_t codepoint = 0;
        if (first >= 0xc2 && first <= 0xdf) {
            width = 2; codepoint = first & 0x1f;
        } else if (first >= 0xe0 && first <= 0xef) {
            width = 3; codepoint = first & 0x0f;
        } else if (first >= 0xf0 && first <= 0xf4) {
            width = 4; codepoint = first & 0x07;
        } else {
            return false;
        }
        if (i + width > value.size()) return false;
        for (std::size_t j = 1; j < width; ++j) {
            const auto next = static_cast<uint8_t>(value[i + j]);
            if ((next & 0xc0) != 0x80) return false;
            codepoint = (codepoint << 6) | (next & 0x3f);
        }
        if ((width == 2 && codepoint < 0x80) || (width == 3 && codepoint < 0x800) ||
            (width == 4 && codepoint < 0x10000) || codepoint > 0x10ffff ||
            (codepoint >= 0xd800 && codepoint <= 0xdfff)) {
            return false;
        }
        i += width;
    }
    return !value.empty();
}
}
